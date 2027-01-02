"""真实 AsyncSession（SQLite/aiosqlite）下的调度器回滚与并发清理测试。"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from app.core import scheduler
from app.core.database import Base
from app.core.utils import normalize_utc_second
from app.models.models import Bangumi, BangumiSeason, Episode
from app.services.data_sources.base import (
    BangumiInfo,
    BangumiUpdateSignal,
    DataSourceError,
    EpisodeInfo,
    EpisodePage,
    upsert_bangumi_infos,
)

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
OLD_PUBLISH = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # 距今 28 天（24h 复查档）
OLD_UPDATE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
NEW_UPDATE = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)


@pytest.fixture
async def sqlite_session_factory(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'scheduler.db'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_wal(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


class _DbSource:
    def __init__(
        self,
        pages: dict[tuple[str, int], EpisodePage] | None = None,
        *,
        signals: dict[str, BangumiUpdateSignal | None] | None = None,
        fail_keywords: set[str] | None = None,
        concurrent_hook=None,
    ):
        self.pages = pages or {}
        self.signals = signals or {}
        self.fail_keywords = fail_keywords or set()
        self.concurrent_hook = concurrent_hook
        self.calls: list[tuple[str, str, int | None]] = []
        self.closed = 0

    async def fetch_episode_page(self, bangumi_id: str, page: int = 1, page_size: int = 100) -> EpisodePage:
        self.calls.append(("page", bangumi_id, page))
        if bangumi_id in self.fail_keywords:
            raise DataSourceError("蜜柑 API 请求失败（HTTP 503）")
        if self.concurrent_hook is not None:
            hook = self.concurrent_hook
            self.concurrent_hook = None
            await hook()
        return self.pages.get(
            (bangumi_id, page),
            EpisodePage(items=[], page=page, page_size=page_size, total=0, has_more=False),
        )

    async def fetch_bangumi_update_signal(self, bangumi_id: str):
        self.calls.append(("signal", bangumi_id, None))
        return self.signals.get(bangumi_id, BangumiUpdateSignal(updated_at=OLD_UPDATE))

    async def close(self):
        self.closed += 1


def _patch_source(monkeypatch, source: _DbSource) -> None:
    async def fake_get_data_source(_name: str):
        return source

    scheduler.clear_calendar_refresh_coverage()
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "get_data_source", fake_get_data_source)
    monkeypatch.setattr(scheduler, "utc_now", lambda: NOW)
    monkeypatch.setattr(scheduler, "_EPISODE_REFRESH_SLEEP_SECONDS", 0.0)


def _page(keyword: str, *, page: int = 1, has_more: bool = False, total: int | None = None) -> EpisodePage:
    return EpisodePage(
        items=[
            EpisodeInfo(
                title=f"[{keyword}] 第 {page} 集",
                episode_number=page,
                resource_id=f"{keyword}-{page}",
                publish_time=OLD_PUBLISH if page > 1 else NOW,
            )
        ],
        page=page,
        page_size=100,
        total=1 if total is None else total,
        has_more=has_more,
    )


def _bangumi(
    keyword: str,
    *,
    episodes: list[Episode] | None = None,
    pending_at: datetime | None = None,
    source_updated_at: datetime | None = OLD_UPDATE,
    last_check: datetime | None = None,
    backfill_next_page: int | None = None,
) -> Bangumi:
    bangumi = Bangumi(
        name=f"番剧 {keyword}",
        keyword=keyword,
        status=0,
        data_source="mikan",
        source_updated_at=source_updated_at,
        is_gray=False,
        episode_sync_pending_at=pending_at,
        last_episode_check_at=last_check,
        episode_check_interval=3600,
        episode_backfill_next_page=backfill_next_page,
    )
    bangumi.episodes = list(episodes or [])
    bangumi.seasons = []
    return bangumi


@pytest.mark.asyncio
async def test_failed_pending_rollback_does_not_block_remaining_pending_active_stale_backfill(
    monkeypatch, sqlite_session_factory
):
    first_pending_at = NEW_UPDATE + timedelta(hours=1)
    second_pending_at = NEW_UPDATE
    stale_episode = Episode(
        bangumi_id=None,
        title="stale-old",
        episode_number=1,
        publish_time=OLD_PUBLISH,
    )
    backfill_recent = Episode(
        bangumi_id=None,
        title="backfill-recent",
        episode_number=1,
        publish_time=NOW - timedelta(days=1),
    )
    failed_pending = _bangumi("fail", pending_at=first_pending_at, source_updated_at=first_pending_at)
    second_pending = _bangumi("pending2", pending_at=second_pending_at, source_updated_at=second_pending_at)
    active = _bangumi("active", last_check=NOW - timedelta(hours=2))
    stale = _bangumi("stale", episodes=[stale_episode], last_check=NOW - timedelta(days=2))
    backfill = _bangumi(
        "backfill",
        episodes=[backfill_recent],
        last_check=NOW,
        backfill_next_page=4,
    )
    async with sqlite_session_factory() as session:
        session.add_all([failed_pending, second_pending, active, stale, backfill])
        await session.commit()

    source = _DbSource(
        pages={
            ("pending2", 1): _page("pending2"),
            ("active", 1): _page("active"),
            ("stale", 1): _page("stale"),
            ("backfill", 4): _page("backfill", page=4, total=301),
        },
        signals={"stale": BangumiUpdateSignal(updated_at=NEW_UPDATE)},
        fail_keywords={"fail"},
    )
    _patch_source(monkeypatch, source)
    monkeypatch.setattr(scheduler, "async_session_maker", sqlite_session_factory)

    await scheduler.refresh_episodes()

    # 首项失败 rollback 后，后续待同步/活跃/停更/回填全部仍执行并各自提交。
    assert source.closed == 1
    assert source.calls[0] == ("page", "fail", 1)
    assert ("page", "fail", 1) in source.calls
    assert ("page", "pending2", 1) in source.calls
    assert ("page", "active", 1) in source.calls
    assert ("signal", "stale", None) in source.calls
    assert ("page", "stale", 1) in source.calls
    assert ("page", "backfill", 4) in source.calls

    async with sqlite_session_factory() as session:
        rows = (
            await session.execute(select(Bangumi).options(selectinload(Bangumi.episodes)))
        ).scalars().all()
        by_keyword = {row.keyword: row for row in rows}

    assert normalize_utc_second(by_keyword["fail"].episode_sync_pending_at) == normalize_utc_second(
        first_pending_at
    )
    assert by_keyword["fail"].episodes == []
    assert by_keyword["fail"].last_episode_check_at is None

    assert by_keyword["pending2"].episode_sync_pending_at is None
    assert [ep.title for ep in by_keyword["pending2"].episodes] == ["[pending2] 第 1 集"]
    assert normalize_utc_second(by_keyword["pending2"].last_episode_check_at) == NOW

    assert normalize_utc_second(by_keyword["active"].last_episode_check_at) == NOW
    assert [ep.title for ep in by_keyword["active"].episodes] == ["[active] 第 1 集"]

    assert normalize_utc_second(by_keyword["stale"].last_episode_check_at) == NOW
    assert normalize_utc_second(by_keyword["stale"].source_updated_at) == NEW_UPDATE
    assert {ep.title for ep in by_keyword["stale"].episodes} == {"stale-old", "[stale] 第 1 集"}

    assert by_keyword["backfill"].episode_backfill_next_page is None
    assert {ep.title for ep in by_keyword["backfill"].episodes} == {
        "backfill-recent",
        "[backfill] 第 4 集",
    }


@pytest.mark.asyncio
async def test_pending_clear_preserves_concurrently_written_newer_marker(monkeypatch, sqlite_session_factory):
    first_marker = NEW_UPDATE
    newer_marker = NEW_UPDATE + timedelta(hours=1)
    initial_last_check = NOW - timedelta(hours=2)
    bangumi = _bangumi(
        "100",
        pending_at=first_marker,
        source_updated_at=first_marker,
        last_check=initial_last_check,
    )
    async with sqlite_session_factory() as session:
        session.add(bangumi)
        await session.commit()

    async def write_newer_marker():
        # 模拟 scheduler 抓剧集期间，日历/手动刷新写入 T2。
        async with sqlite_session_factory() as concurrent_session:
            await concurrent_session.execute(
                update(Bangumi)
                .where(Bangumi.keyword == "100")
                .values(
                    episode_sync_pending_at=newer_marker,
                    source_updated_at=newer_marker,
                    updated_at=NOW,
                )
            )
            await concurrent_session.commit()

    source = _DbSource(
        pages={("100", 1): _page("100")},
        concurrent_hook=write_newer_marker,
    )
    _patch_source(monkeypatch, source)
    monkeypatch.setattr(scheduler, "async_session_maker", sqlite_session_factory)

    await scheduler.refresh_episodes()

    async with sqlite_session_factory() as session:
        row = (
            await session.execute(
                select(Bangumi).options(selectinload(Bangumi.episodes)).where(Bangumi.keyword == "100")
            )
        ).scalar_one()
        assert normalize_utc_second(row.episode_sync_pending_at) == normalize_utc_second(newer_marker)
        assert normalize_utc_second(row.source_updated_at) == normalize_utc_second(newer_marker)
        assert normalize_utc_second(row.last_episode_check_at) == normalize_utc_second(initial_last_check)
        assert [ep.title for ep in row.episodes] == ["[100] 第 1 集"]

    # 下一轮消费 T2：证明新标记没有被覆盖丢失，且能正常清理并写入新的检查状态。
    source.concurrent_hook = None
    source.pages[("100", 1)] = EpisodePage(
        items=[
            EpisodeInfo(
                title="[100] 第 2 集",
                episode_number=2,
                resource_id="100-2",
                publish_time=NOW,
            )
        ],
        page=1,
        page_size=100,
        total=2,
        has_more=False,
    )
    await scheduler.refresh_episodes()

    async with sqlite_session_factory() as session:
        row = (
            await session.execute(
                select(Bangumi).options(selectinload(Bangumi.episodes)).where(Bangumi.keyword == "100")
            )
        ).scalar_one()
        assert row.episode_sync_pending_at is None
        assert normalize_utc_second(row.last_episode_check_at) == NOW
        assert {ep.title for ep in row.episodes} == {"[100] 第 1 集", "[100] 第 2 集"}


@pytest.mark.asyncio
async def test_old_season_calendar_refresh_pending_signal_syncs_episodes_and_keeps_seasons(
    monkeypatch, sqlite_session_factory
):
    existing = Bangumi(
        name="番剧 100",
        keyword="100",
        status=0,
        data_source="mikan",
        source_updated_at=OLD_UPDATE,
        is_gray=False,
    )
    existing.seasons = [BangumiSeason(year=2025, season="冬")]
    async with sqlite_session_factory() as session:
        session.add(existing)
        await session.commit()

    class _CalendarSource:
        def __init__(self):
            self.calls: list[tuple[int | None, str | None]] = []
            self.closed = 0

        async def fetch_and_save_bangumi(self, session, year=None, season=None):
            self.calls.append((year, season))
            if (year, season) != (2026, "秋"):
                return []
            info = BangumiInfo(
                name="番剧 100",
                keyword="100",
                data_source="mikan",
                seasons=[(2026, "秋")],
                source_updated_at=NEW_UPDATE,
                is_gray=False,
            )
            await upsert_bangumi_infos(session, [info])
            return [info]

        async def close(self):
            self.closed += 1

    calendar_source = _CalendarSource()

    async def fake_get_calendar_source(_name: str):
        return calendar_source

    scheduler.clear_calendar_refresh_coverage()
    monkeypatch.setattr(scheduler, "async_session_maker", sqlite_session_factory)
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "get_data_source", fake_get_calendar_source)
    monkeypatch.setattr(scheduler, "utc_now", lambda: NOW)
    monkeypatch.setattr(scheduler, "_EPISODE_REFRESH_SLEEP_SECONDS", 0.0)

    try:
        await scheduler.refresh_recent_old_seasons()

        assert calendar_source.calls == [
            (2026, "秋"),
            (2026, "夏"),
            (2026, "春"),
            (2026, "冬"),
        ]
        assert calendar_source.closed == 4
        coverage = scheduler._calendar_refresh_coverage[("mikan", 2026, "秋")]
        assert scheduler._coverage_is_fresh(coverage, NOW)
        assert coverage.keywords == {"100"}

        async with sqlite_session_factory() as session:
            row = (
                await session.execute(
                    select(Bangumi)
                    .options(selectinload(Bangumi.episodes), selectinload(Bangumi.seasons))
                    .where(Bangumi.keyword == "100")
                )
            ).scalar_one()
            assert normalize_utc_second(row.source_updated_at) == NEW_UPDATE
            assert normalize_utc_second(row.episode_sync_pending_at) == NEW_UPDATE
            assert {(season.year, season.season) for season in row.seasons} == {
                (2025, "冬"),
                (2026, "秋"),
            }

        episode_source = _DbSource(
            pages={("100", 1): _page("100")},
            signals={"100": BangumiUpdateSignal(updated_at=NEW_UPDATE)},
        )

        async def fake_get_episode_source(_name: str):
            return episode_source

        monkeypatch.setattr(scheduler, "get_data_source", fake_get_episode_source)
        await scheduler.refresh_episodes()

        # 旧季 updatedAt 变化写入的 pending 直接拉剧集，无需额外请求详情 updatedAt。
        assert episode_source.calls == [("page", "100", 1)]
        async with sqlite_session_factory() as session:
            row = (
                await session.execute(
                    select(Bangumi)
                    .options(selectinload(Bangumi.episodes))
                    .where(Bangumi.keyword == "100")
                )
            ).scalar_one()
            assert row.episode_sync_pending_at is None
            assert normalize_utc_second(row.last_episode_check_at) == NOW
            assert [episode.title for episode in row.episodes] == ["[100] 第 1 集"]
    finally:
        scheduler.clear_calendar_refresh_coverage()
