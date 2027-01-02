"""剧集定时刷新：停更番低频轻量复查与幂等入库测试（不连数据库/上游）。"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.sql.dml import Update

from app.core import scheduler
from app.models.models import Bangumi, BangumiSeason, Episode
from app.services.data_sources.base import BangumiUpdateSignal, DataSourceError, EpisodeInfo, EpisodePage

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
OLD_PUBLISH = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # 距今 28 天，>15 且 <=30（24h 复查档）
OLD_UPDATE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
NEW_UPDATE = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)


def _season(year: int = 2027, season: str = "冬") -> BangumiSeason:
    return BangumiSeason(year=year, season=season)


class _FakeResult:
    def __init__(self, rows, *, rowcount: int = 0):
        self._rows = rows
        self.rowcount = rowcount

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, bangumis: list[Bangumi], *, commit_error: Exception | None = None):
        self.bangumis = bangumis
        self.added: list[object] = []
        self.commits = 0
        self.rollbacks = 0
        self.commit_error = commit_error
        self._update_rollback: list[tuple[Bangumi, dict[str, object]]] | None = None

    async def execute(self, stmt):
        if isinstance(stmt, Update):
            return self._apply_update(stmt)
        return _FakeResult(self.bangumis)

    def _apply_update(self, stmt: Update) -> _FakeResult:
        values = {
            column.name: getattr(bind, "value", bind)
            for column, bind in stmt._values.items()
        }
        criteria = [
            (criterion.left.name, getattr(criterion.right, "value", criterion.right))
            for criterion in stmt._where_criteria
        ]
        matched = [
            bangumi
            for bangumi in self.bangumis
            if all(getattr(bangumi, name) == value for name, value in criteria)
        ]
        self._update_rollback = [
            (bangumi, {name: getattr(bangumi, name) for name in values})
            for bangumi in matched
        ]
        for bangumi in matched:
            for name, value in values.items():
                if name == "updated_at" and value is None:
                    continue
                setattr(bangumi, name, value)
        return _FakeResult([], rowcount=len(matched))

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1
        if self.commit_error is not None:
            raise self.commit_error
        # 模拟提交后下一轮重新加载数据库：把新增剧集并入所属番剧，便于测试跨轮幂等。
        for obj in self.added:
            if not isinstance(obj, Episode):
                continue
            for bangumi in self.bangumis:
                if bangumi.id == obj.bangumi_id and all(ep.title != obj.title for ep in bangumi.episodes):
                    bangumi.episodes.append(obj)
                    break
        self._update_rollback = None

    async def rollback(self):
        self.rollbacks += 1
        if self._update_rollback is not None:
            for bangumi, previous in self._update_rollback:
                for name, value in previous.items():
                    setattr(bangumi, name, value)
            self._update_rollback = None


class _FakeSessionMaker:
    def __init__(self, session: _FakeSession):
        self.session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


class _FakeSource:
    def __init__(
        self,
        *,
        signal: BangumiUpdateSignal | None = None,
        episodes: list[EpisodeInfo] | None = None,
        signal_exc: Exception | None = None,
        episodes_exc: Exception | None = None,
    ):
        self.signal = signal
        self.episodes = list(episodes or [])
        self.signal_exc = signal_exc
        self.episodes_exc = episodes_exc
        self.signal_calls: list[str] = []
        self.episode_calls: list[tuple[str, int]] = []
        self.closed = 0
        self.active = 0
        self.max_active = 0
        self.call_order: list[tuple[str, str]] = []

    async def fetch_bangumi_update_signal(self, bangumi_id: str):
        self.call_order.append(("signal", bangumi_id, None))
        self.signal_calls.append(bangumi_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            if self.signal_exc is not None:
                raise self.signal_exc
            return self.signal
        finally:
            self.active -= 1

    async def fetch_episode_of_bangumi(self, bangumi_id: str, max_page: int = 3):
        self.call_order.append(("episodes", bangumi_id, None))
        self.episode_calls.append((bangumi_id, max_page))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            if self.episodes_exc is not None:
                raise self.episodes_exc
            return self.episodes
        finally:
            self.active -= 1

    async def close(self):
        self.closed += 1


class _FakePagedSource:
    """支持按页返回剧集元数据的测试数据源（模拟蜜柑 fetch_episode_page）。"""

    def __init__(
        self,
        pages: dict[tuple[str, int], EpisodePage] | None = None,
        *,
        signal: BangumiUpdateSignal | None = None,
        signals: dict[str, BangumiUpdateSignal | None] | None = None,
        page_error: Exception | None = None,
    ):
        self.pages = pages or {}
        self.signal = signal
        self.signals = signals or {}
        self.page_error = page_error
        self.call_order: list[tuple[str, str, int | None]] = []
        self.page_calls: list[tuple[str, int, int]] = []
        self.signal_calls: list[str] = []
        self.closed = 0
        self.active = 0
        self.max_active = 0

    async def fetch_episode_page(self, bangumi_id: str, page: int = 1, page_size: int = 100) -> EpisodePage:
        self.call_order.append(("page", bangumi_id, page))
        self.page_calls.append((bangumi_id, page, page_size))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            if self.page_error is not None:
                raise self.page_error
            return self.pages.get(
                (bangumi_id, page),
                EpisodePage(items=[], page=page, page_size=page_size, total=0, has_more=False),
            )
        finally:
            self.active -= 1

    async def fetch_bangumi_update_signal(self, bangumi_id: str):
        self.call_order.append(("signal", bangumi_id, None))
        self.signal_calls.append(bangumi_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            return self.signals.get(bangumi_id, self.signal)
        finally:
            self.active -= 1

    async def close(self):
        self.closed += 1

    @property
    def request_count(self) -> int:
        return len(self.page_calls) + len(self.signal_calls)


def _bangumi(
    *,
    bangumi_id: int = 1,
    keyword: str = "100",
    episodes: list[Episode] | None = None,
    source_updated_at: datetime | None = OLD_UPDATE,
    last_episode_check_at: datetime | None = None,
    episode_check_interval: int | None = 3600,
    seasons: list[BangumiSeason] | None = None,
    episode_sync_pending_at: datetime | None = None,
    episode_backfill_next_page: int | None = None,
    episode_backfill_capped_total: int | None = None,
) -> Bangumi:
    bangumi = Bangumi(
        id=bangumi_id,
        name=f"番剧 {bangumi_id}",
        keyword=keyword,
        data_source="mikan",
        status=0,
        source_updated_at=source_updated_at,
        last_episode_check_at=last_episode_check_at,
        episode_check_interval=episode_check_interval,
        episode_sync_pending_at=episode_sync_pending_at,
        episode_backfill_next_page=episode_backfill_next_page,
        episode_backfill_capped_total=episode_backfill_capped_total,
    )
    bangumi.episodes = list(episodes if episodes is not None else [])
    bangumi.seasons = list(seasons if seasons is not None else [])
    return bangumi


def _episode(
    title: str,
    publish_time: datetime | None = OLD_PUBLISH,
    *,
    bangumi_id: int = 1,
    episode_id: int | None = None,
) -> Episode:
    return Episode(
        id=episode_id,
        bangumi_id=bangumi_id,
        title=title,
        episode_number=1,
        publish_time=publish_time,
    )


def _setup(monkeypatch, session: _FakeSession, source: _FakeSource, *, now: datetime = NOW) -> None:
    scheduler.clear_calendar_refresh_coverage()
    monkeypatch.setattr(scheduler, "async_session_maker", lambda: _FakeSessionMaker(session))
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])

    async def fake_get_data_source(_name: str):
        return source

    monkeypatch.setattr(scheduler, "get_data_source", fake_get_data_source)
    monkeypatch.setattr(scheduler, "utc_now", lambda: now)
    monkeypatch.setattr(scheduler, "_EPISODE_REFRESH_SLEEP_SECONDS", 0.0)


@pytest.mark.asyncio
async def test_stale_bangumi_over_15_days_is_still_rechecked_without_full_fetch(monkeypatch):
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01")],
        last_episode_check_at=NOW - timedelta(days=2),
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    # 停更 > 15 天仍然进入复查；上游无变化时只打轻量信号，不抓全量剧集
    assert source.signal_calls == ["100"]
    assert source.episode_calls == []
    assert source.closed == 1
    assert bangumi.last_episode_check_at == NOW
    assert bangumi.episode_check_interval == scheduler._EPISODE_STALE_RECHECK_INTERVAL
    assert [ep.title for ep in bangumi.episodes] == ["[A] 番剧 01"]
    assert session.added == []
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_stale_bangumi_waits_for_low_frequency_interval(monkeypatch):
    last_check = NOW - timedelta(hours=1)
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01")],
        last_episode_check_at=last_check,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.signal_calls == []
    assert bangumi.last_episode_check_at == last_check
    assert session.commits == 0


@pytest.mark.asyncio
async def test_stale_bangumi_with_new_upstream_update_fetches_and_dedupes_episodes(monkeypatch):
    existing = _episode("[A] 番剧 01")
    bangumi = _bangumi(
        episodes=[existing],
        last_episode_check_at=NOW - timedelta(days=2),
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(
        signal=BangumiUpdateSignal(updated_at=NEW_UPDATE),
        episodes=[
            EpisodeInfo(
                title="[A] 番剧 01",
                episode_number=1,
                torrent_url="https://mikan.example/1.torrent",
                publish_time=OLD_PUBLISH,
            ),
            EpisodeInfo(
                title="[A] 番剧 02",
                episode_number=2,
                torrent_url="https://mikan.example/2.torrent",
                magnet_url="magnet:?xt=urn:btih:2",
                publish_time=datetime(2027, 1, 2, 9, 0, tzinfo=UTC),
            ),
        ],
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.signal_calls == ["100"]
    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    # 已有剧集不重复插入，只补全缺失链接
    assert existing.torrent_url == "https://mikan.example/1.torrent"
    assert len(session.added) == 1
    added = session.added[0]
    assert isinstance(added, Episode)
    assert added.title == "[A] 番剧 02"
    assert added.bangumi_id == 1
    assert added.episode_number == 2
    assert added.magnet_url == "magnet:?xt=urn:btih:2"
    assert bangumi.source_updated_at == NEW_UPDATE
    assert bangumi.last_episode_check_at == NOW
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_stale_signal_microseconds_within_same_second_is_not_misjudged_as_update(monkeypatch):
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01")],
        last_episode_check_at=NOW - timedelta(days=2),
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(
        signal=BangumiUpdateSignal(updated_at=OLD_UPDATE + timedelta(microseconds=999999))
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    # 本地 OLD_UPDATE 是 MySQL DATETIME(0) 的整秒值；同一秒内的微秒不应反复误判为变化。
    assert source.signal_calls == ["100"]
    assert source.episode_calls == []
    assert bangumi.last_episode_check_at == NOW
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_stale_bangumi_calendar_advanced_timestamp_triggers_fetch(monkeypatch):
    # 日历刷新可能已把 source_updated_at 推进到最新 updatedAt；只要该时间晚于上次剧集检查，
    # 仍应补拉一次剧集，不能因为两处相等而永久漏掉新集。
    last_check = NOW - timedelta(days=2)
    newer_update = NEW_UPDATE
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01")],
        source_updated_at=newer_update,
        last_episode_check_at=last_check,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(
        signal=BangumiUpdateSignal(updated_at=newer_update),
        episodes=[EpisodeInfo(title="[A] 番剧 02", episode_number=2)],
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.signal_calls == ["100"]
    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert len(session.added) == 1
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_stale_bangumi_exception_keeps_candidate_for_retry(monkeypatch):
    last_check = NOW - timedelta(days=2)
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01")],
        last_episode_check_at=last_check,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(signal_exc=DataSourceError("蜜柑 API 请求失败（HTTP 503）"))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.signal_calls == ["100"]
    assert source.episode_calls == []
    assert session.rollbacks == 1
    assert session.commits == 0
    assert bangumi.last_episode_check_at == last_check
    assert [ep.title for ep in bangumi.episodes] == ["[A] 番剧 01"]

    # 异常没有推进检查时间，下一轮仍会复查并正常记录结果（不会被永久丢弃）
    source.signal_exc = None
    source.signal = BangumiUpdateSignal(updated_at=OLD_UPDATE)
    await scheduler.refresh_episodes()

    assert source.signal_calls == ["100", "100"]
    assert bangumi.last_episode_check_at == NOW
    assert session.commits == 1
    assert source.closed == 2


@pytest.mark.asyncio
async def test_bangumi_without_local_episodes_fetches_episodes(monkeypatch):
    bangumi = _bangumi(
        episodes=[],
        last_episode_check_at=NOW - timedelta(hours=2),
        episode_check_interval=3600,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(
        signal=BangumiUpdateSignal(updated_at=OLD_UPDATE),
        episodes=[EpisodeInfo(title="[A] 番剧 01", episode_number=1, publish_time=OLD_PUBLISH)],
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.signal_calls == []
    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert len(session.added) == 1
    assert session.added[0].title == "[A] 番剧 01"
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_episode_refresh_respects_active_and_stale_batch_limits(monkeypatch):
    active = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(i + 1000),
            episodes=[],
            last_episode_check_at=NOW - timedelta(hours=2),
        )
        for i in range(scheduler._EPISODE_REFRESH_BATCH_SIZE + 5)
    ]
    stale_base = scheduler._EPISODE_REFRESH_BATCH_SIZE + 10
    stale = [
        _bangumi(
            bangumi_id=stale_base + i + 1,
            keyword=str(stale_base + i + 1),
            episodes=[_episode(f"[A] 停更 {i} 01")],
            last_episode_check_at=NOW - timedelta(days=2),
        )
        for i in range(scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE + 5)
    ]
    session = _FakeSession([*active, *stale])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert len(source.episode_calls) == scheduler._EPISODE_REFRESH_BATCH_SIZE
    assert len(source.signal_calls) == scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE
    # 停更复查与活跃刷新都必须串行（并发上限 1），避免一轮内同时打爆上游
    assert source.max_active == 1
    assert source.closed == 1

    checked_ids = {b.id for b in active if b.last_episode_check_at == NOW}
    stale_checked_ids = {b.id for b in stale if b.last_episode_check_at == NOW}
    assert len(checked_ids) == scheduler._EPISODE_REFRESH_BATCH_SIZE
    assert len(stale_checked_ids) == scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE


@pytest.mark.asyncio
async def test_refresh_bangumi_calendar_closes_source_when_fetch_and_save_raises(monkeypatch):
    class _FailingCalendarSource:
        def __init__(self):
            self.calls: list[tuple[int | None, str | None]] = []
            self.closed = 0

        async def fetch_and_save_bangumi(self, session, year=None, season=None):
            self.calls.append((year, season))
            raise DataSourceError("蜜柑 API 请求失败（HTTP 503）")

        async def close(self):
            self.closed += 1

    source = _FailingCalendarSource()
    session = _FakeSession([])
    scheduler.clear_calendar_refresh_coverage()
    scheduler.record_calendar_refresh_success(
        "mikan", 2027, "冬", [], refreshed_at=datetime(2020, 1, 1, tzinfo=UTC)
    )
    monkeypatch.setattr(scheduler, "async_session_maker", lambda: _FakeSessionMaker(session))
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "current_anime_season", lambda: (2027, "冬"))

    async def fake_get_data_source(_name: str):
        return source

    monkeypatch.setattr(scheduler, "get_data_source", fake_get_data_source)

    await scheduler.refresh_bangumi_calendar()

    assert source.calls == [(2027, "冬")]
    assert source.closed == 1
    assert not scheduler.calendar_refresh_lock.locked()
    assert not scheduler._coverage_is_fresh(
        scheduler._calendar_refresh_coverage[("mikan", 2027, "冬")],
        scheduler.utc_now(),
    )
    scheduler.clear_calendar_refresh_coverage()


@pytest.mark.asyncio
async def test_refresh_bangumi_calendar_waits_for_lock_instead_of_skipping(monkeypatch):
    class _CalendarSource:
        def __init__(self):
            self.calls: list[tuple[int | None, str | None]] = []
            self.closed = 0

        async def fetch_and_save_bangumi(self, session, year=None, season=None):
            self.calls.append((year, season))
            return []

        async def close(self):
            self.closed += 1

    source = _CalendarSource()
    session = _FakeSession([])
    monkeypatch.setattr(scheduler, "async_session_maker", lambda: _FakeSessionMaker(session))
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "current_anime_season", lambda: (2027, "冬"))

    async def fake_get_data_source(_name: str):
        return source

    monkeypatch.setattr(scheduler, "get_data_source", fake_get_data_source)
    scheduler.clear_calendar_refresh_coverage()
    test_lock = asyncio.Lock()
    monkeypatch.setattr(scheduler, "calendar_refresh_lock", test_lock)

    await test_lock.acquire()
    try:
        task = asyncio.create_task(scheduler.refresh_bangumi_calendar())
        await asyncio.sleep(0)
        assert source.calls == []
        assert not task.done()
    finally:
        test_lock.release()

    await task

    assert source.calls == [(2027, "冬")]
    assert source.closed == 1
    assert not test_lock.locked()
    scheduler.clear_calendar_refresh_coverage()


@pytest.mark.asyncio
async def test_pending_sync_uses_calendar_signal_without_detail_request_and_clears_on_success(monkeypatch):
    existing = _episode("[A] 番剧 01", publish_time=NOW - timedelta(days=1))
    bangumi = _bangumi(
        episodes=[existing],
        seasons=[_season()],
        episode_sync_pending_at=NEW_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=2),
        episode_check_interval=3600,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(
        episodes=[
            EpisodeInfo(
                title="[A] 番剧 02",
                episode_number=2,
                torrent_url="https://mikan.example/2.torrent",
                resource_id="2",
                publish_time=NOW,
            )
        ]
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    # 日历刷新已给过 updatedAt 变化信号：待同步直接拉前 3 页，不再多打一次详情接口。
    assert source.signal_calls == []
    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert bangumi.episode_sync_pending_at is None
    assert bangumi.last_episode_check_at == NOW
    assert [ep.title for ep in bangumi.episodes] == ["[A] 番剧 01", "[A] 番剧 02"]
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_pending_sync_failure_rolls_back_and_keeps_marker_for_retry(monkeypatch):
    existing = _episode("[A] 番剧 01", publish_time=NOW - timedelta(days=1))
    last_check = NOW - timedelta(hours=2)
    bangumi = _bangumi(
        episodes=[existing],
        seasons=[_season()],
        episode_sync_pending_at=NEW_UPDATE,
        last_episode_check_at=last_check,
        episode_check_interval=3600,
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(episodes_exc=DataSourceError("蜜柑 API 请求失败（HTTP 503）"))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert session.rollbacks == 1
    assert session.commits == 0
    assert bangumi.episode_sync_pending_at == NEW_UPDATE
    assert bangumi.last_episode_check_at == last_check
    assert [ep.title for ep in bangumi.episodes] == ["[A] 番剧 01"]

    # 下一轮仍保留待同步标记并重试成功；不引入退避定时器。
    source.episodes_exc = None
    source.episodes = [EpisodeInfo(title="[A] 番剧 02", episode_number=2, resource_id="2", publish_time=NOW)]
    await scheduler.refresh_episodes()

    assert source.episode_calls == [("100", 3), ("100", 3)]
    assert bangumi.episode_sync_pending_at is None
    assert bangumi.last_episode_check_at == NOW
    assert session.commits == 1
    assert source.closed == 2


@pytest.mark.asyncio
async def test_pending_commit_failure_restores_marker_and_scheduler_state(monkeypatch):
    last_check = NOW - timedelta(hours=2)
    bangumi = _bangumi(
        episodes=[_episode("[A] 番剧 01", publish_time=NOW - timedelta(days=1))],
        seasons=[_season()],
        episode_sync_pending_at=NEW_UPDATE,
        last_episode_check_at=last_check,
        episode_check_interval=3600,
    )
    session = _FakeSession([bangumi], commit_error=RuntimeError("database write failed"))
    source = _FakeSource(episodes=[EpisodeInfo(title="[A] 番剧 02", episode_number=2, resource_id="2")])
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert session.rollbacks == 1
    assert session.commits == 1
    assert bangumi.episode_sync_pending_at == NEW_UPDATE
    assert bangumi.last_episode_check_at == last_check
    assert bangumi.episode_check_interval == 3600
    assert bangumi.episode_backfill_next_page is None


@pytest.mark.asyncio
async def test_pending_batch_prioritizes_latest_changes_caps_batch_and_keeps_fallback_tasks(monkeypatch):
    pending = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(2000 + i),
            episodes=[_episode(f"待同步 {i} 01", publish_time=NOW - timedelta(days=1))],
            episode_sync_pending_at=NOW - timedelta(minutes=i),
            last_episode_check_at=NOW - timedelta(hours=2),
        )
        for i in range(scheduler._EPISODE_PENDING_BATCH_SIZE + 5)
    ]
    active = [
        _bangumi(
            bangumi_id=100 + i,
            keyword=str(3000 + i),
            episodes=[_episode(f"活跃 {i} 01", publish_time=NOW - timedelta(days=1))],
            last_episode_check_at=NOW - timedelta(hours=2),
            episode_check_interval=3600,
        )
        for i in range(2)
    ]
    stale = [
        _bangumi(
            bangumi_id=200 + i,
            keyword=str(4000 + i),
            episodes=[_episode(f"停更 {i} 01")],
            last_episode_check_at=NOW - timedelta(days=2),
        )
        for i in range(2)
    ]
    session = _FakeSession([*pending, *active, *stale])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE), episodes=[])
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    # 待同步按最新变化倒序，每轮最多 10 部；剩余 5 部保留待下一轮。
    pending_calls = [kw for kind, kw, _ in source.call_order if kind == "episodes" and kw.startswith("2")]
    assert pending_calls == [str(2000 + i) for i in range(scheduler._EPISODE_PENDING_BATCH_SIZE)]
    for bangumi in pending[:scheduler._EPISODE_PENDING_BATCH_SIZE]:
        assert bangumi.episode_sync_pending_at is None
    for bangumi in pending[scheduler._EPISODE_PENDING_BATCH_SIZE:]:
        assert bangumi.episode_sync_pending_at is not None

    # 大批待同步不能饿死独立预算的活跃兜底与停更复查。
    assert [kw for kind, kw, _ in source.call_order if kind == "episodes" and kw.startswith("3")] == ["3000", "3001"]
    assert source.signal_calls == ["4000", "4001"]
    assert source.max_active == 1
    # 待同步优先于活跃兜底与停更复查。
    kinds = [kind for kind, _, page in source.call_order]
    first_active_index = next(i for i, (kind, kw, _) in enumerate(source.call_order) if kw.startswith("3"))
    assert all(i < first_active_index for i in range(len(pending_calls)))
    assert kinds[-2:] == ["signal", "signal"]

    # 下一轮继续消费剩余待同步项（持久化标记不丢）。
    source2 = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE), episodes=[])
    _setup(monkeypatch, session, source2)
    await scheduler.refresh_episodes()

    assert all(bangumi.episode_sync_pending_at is None for bangumi in pending)
    assert [kw for kind, kw, _ in source2.call_order if kind == "episodes" and kw.startswith("2")] == [
        str(2000 + i) for i in range(scheduler._EPISODE_PENDING_BATCH_SIZE, len(pending))
    ]


@pytest.mark.asyncio
async def test_current_season_unchanged_signal_uses_24h_fallback_while_other_bangumi_keep_adaptive_cadence(
    monkeypatch,
):
    current = _bangumi(
        bangumi_id=1,
        keyword="1100",
        episodes=[_episode("当前季", NOW - timedelta(days=1))],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=5),
        episode_check_interval=3600,
        seasons=[_season(2027, "冬")],
    )
    non_current = _bangumi(
        bangumi_id=2,
        keyword="1200",
        episodes=[_episode("历史季", NOW - timedelta(days=1), bangumi_id=2)],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=5),
        episode_check_interval=3600,
        seasons=[_season(2026, "秋")],
    )
    missing_signal = _bangumi(
        bangumi_id=3,
        keyword="1300",
        episodes=[_episode("无信号当前季", NOW - timedelta(days=1), bangumi_id=3)],
        source_updated_at=None,
        last_episode_check_at=NOW - timedelta(hours=5),
        episode_check_interval=3600,
        seasons=[_season(2027, "冬")],
    )
    session = _FakeSession([current, non_current, missing_signal])
    source = _FakeSource(episodes=[])
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success(
        "mikan",
        2027,
        "冬",
        [current, missing_signal],
        refreshed_at=NOW,
    )

    await scheduler.refresh_episodes()

    # 当前季已被成功刷新覆盖且未满 24h：有信号只保留 24h 兜底，空 updatedAt 完全跳过例行拉取。
    assert "1100" not in [kw for kw, _ in source.episode_calls]
    assert "1300" not in [kw for kw, _ in source.episode_calls]
    # 未被本次覆盖范围命中的历史季番剧：保留原有 1h–12h 自适应兜底。
    assert source.episode_calls == [("1200", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert current.last_episode_check_at == NOW - timedelta(hours=5)
    assert missing_signal.last_episode_check_at == NOW - timedelta(hours=5)
    assert non_current.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_current_season_signal_due_at_24h_safety_fallback(monkeypatch):
    bangumi = _bangumi(
        keyword="1100",
        episodes=[_episode("当前季", NOW - timedelta(days=1))],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=25),
        episode_check_interval=3600,
        seasons=[_season(2027, "冬")],
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(episodes=[])
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success("mikan", 2027, "冬", [bangumi], refreshed_at=NOW)

    await scheduler.refresh_episodes()

    assert source.episode_calls == [("1100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_covered_current_stale_bangumi_skips_detail_and_uses_24h_full_fallback(monkeypatch):
    bangumi = _bangumi(
        keyword="1100",
        episodes=[_episode("停更番", OLD_PUBLISH)],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=2),
        seasons=[_season(2027, "冬")],
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(episodes=[])
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success("mikan", 2027, "冬", [bangumi], refreshed_at=NOW)

    await scheduler.refresh_episodes()

    # 当前季覆盖：不逐部请求详情 updatedAt；未满 24h 也不全量兜底。
    assert source.signal_calls == []
    assert source.episode_calls == []
    assert bangumi.last_episode_check_at == NOW - timedelta(hours=2)

    bangumi.last_episode_check_at = NOW - timedelta(hours=25)
    await scheduler.refresh_episodes()

    assert source.signal_calls == []
    assert source.episode_calls == [("1100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_covered_old_season_with_signal_relies_on_daily_batch_without_per_bangumi_fallback(monkeypatch):
    bangumi = _bangumi(
        keyword="1100",
        episodes=[_episode("旧季停更番", OLD_PUBLISH)],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(days=3),
        seasons=[_season(2026, "秋")],
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(episodes=[])
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success("mikan", 2026, "秋", [bangumi], refreshed_at=NOW)

    await scheduler.refresh_episodes()

    # 最近 4 旧季由日级批量刷新信号兜底：覆盖新鲜时既不查详情也不再逐部拉 3 页。
    assert source.signal_calls == []
    assert source.episode_calls == []
    assert bangumi.last_episode_check_at == NOW - timedelta(days=3)


@pytest.mark.asyncio
async def test_covered_old_season_without_local_episodes_still_fetches_and_schedules_backfill(monkeypatch):
    bangumi = _bangumi(
        keyword="1100",
        episodes=[],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=None,
        seasons=[_season(2026, "秋")],
    )
    session = _FakeSession([bangumi])
    pages = {
        ("1100", page): EpisodePage(
            items=[
                EpisodeInfo(
                    title=f"[A] 第 {page} 页",
                    episode_number=page,
                    resource_id=f"1100-{page}",
                    publish_time=OLD_PUBLISH,
                )
            ],
            page=page,
            page_size=100,
            total=1000,
            has_more=True,
        )
        for page in (1, 2, 3)
    }
    source = _FakePagedSource(pages)
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success("mikan", 2026, "秋", [bangumi], refreshed_at=NOW)

    await scheduler.refresh_episodes()

    # 旧季覆盖的“零本地剧集”遗留行不能跳过：仍拉前 3 页并建立历史回填游标。
    assert source.signal_calls == []
    assert source.page_calls == [("1100", 1, 100), ("1100", 2, 100), ("1100", 3, 100)]
    assert bangumi.episode_backfill_next_page == 4
    assert bangumi.last_episode_check_at == NOW
    assert len(session.added) == 3


@pytest.mark.asyncio
async def test_covered_quarter_empty_updated_at_skips_until_batch_signal_marks_pending(monkeypatch):
    covered = _bangumi(
        bangumi_id=1,
        keyword="100",
        episodes=[_episode("空信号番", OLD_PUBLISH)],
        source_updated_at=None,
        last_episode_check_at=None,
        seasons=[_season(2027, "冬")],
    )
    outside_scope = _bangumi(
        bangumi_id=2,
        keyword="101",
        episodes=[_episode("未覆盖番", OLD_PUBLISH, bangumi_id=2)],
        source_updated_at=None,
        last_episode_check_at=None,
        seasons=[_season(2027, "冬")],
    )
    session = _FakeSession([covered, outside_scope])
    source = _FakeSource(episodes=[])
    _setup(monkeypatch, session, source)
    # 同季但不在本次成功刷新返回范围（keyword）内的番剧不算覆盖。
    scheduler.record_calendar_refresh_success("mikan", 2027, "冬", [covered], refreshed_at=NOW)

    await scheduler.refresh_episodes()

    assert source.signal_calls == ["101"]
    assert source.episode_calls == []
    assert covered.last_episode_check_at is None
    assert outside_scope.last_episode_check_at == NOW

    # 批量刷新随后拿到非空 updatedAt -> upsert 写入 pending -> 下一轮优先拉剧集。
    covered.source_updated_at = NEW_UPDATE
    covered.episode_sync_pending_at = NEW_UPDATE
    source.episodes = [EpisodeInfo(title="[A] 新集", episode_number=2, publish_time=NOW)]
    await scheduler.refresh_episodes()

    assert source.episode_calls == [("100", scheduler._EPISODE_REFRESH_MAX_PAGE)]
    assert covered.episode_sync_pending_at is None
    assert covered.last_episode_check_at == NOW


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["failed", "expired", "cleared"])
async def test_covered_stale_falls_back_to_detail_after_refresh_failure_or_expiry(monkeypatch, scenario):
    bangumi = _bangumi(
        keyword="1100",
        episodes=[_episode("停更番", OLD_PUBLISH)],
        source_updated_at=OLD_UPDATE,
        last_episode_check_at=NOW - timedelta(days=2),
        seasons=[_season(2026, "秋")],
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE), episodes=[])
    _setup(monkeypatch, session, source)
    if scenario == "failed":
        scheduler.record_calendar_refresh_success(
            "mikan", 2026, "秋", [bangumi], refreshed_at=NOW - timedelta(hours=1)
        )
        scheduler.record_calendar_refresh_failure("mikan", 2026, "秋", failed_at=NOW)
    elif scenario == "expired":
        scheduler.record_calendar_refresh_success(
            "mikan", 2026, "秋", [bangumi], refreshed_at=NOW - timedelta(hours=25)
        )
    else:
        # 进程重启后覆盖状态清空。
        scheduler.record_calendar_refresh_success("mikan", 2026, "秋", [bangumi], refreshed_at=NOW)
        scheduler.clear_calendar_refresh_coverage()

    await scheduler.refresh_episodes()

    assert source.signal_calls == ["1100"]
    assert source.episode_calls == []
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(days=15), None),
        (timedelta(days=15, seconds=1), scheduler._EPISODE_STALE_RECHECK_INTERVAL),
        (timedelta(days=30), scheduler._EPISODE_STALE_RECHECK_INTERVAL),
        (timedelta(days=30, seconds=1), scheduler._EPISODE_STALE_MID_INTERVAL),
        (timedelta(days=90), scheduler._EPISODE_STALE_MID_INTERVAL),
        (timedelta(days=90, seconds=1), scheduler._EPISODE_STALE_OLD_INTERVAL),
        (timedelta(days=365), scheduler._EPISODE_STALE_OLD_INTERVAL),
        (timedelta(days=365, seconds=1), scheduler._EPISODE_STALE_ANCIENT_INTERVAL),
    ],
)
def test_stale_recheck_interval_boundaries_only_upgrade_after_threshold(age, expected):
    assert scheduler._stale_recheck_interval(NOW - age, NOW) == expected
    assert scheduler._stale_recheck_interval(None, NOW) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("age_days", "interval"),
    [
        (16, scheduler._EPISODE_STALE_RECHECK_INTERVAL),
        (40, scheduler._EPISODE_STALE_MID_INTERVAL),
        (100, scheduler._EPISODE_STALE_OLD_INTERVAL),
        (400, scheduler._EPISODE_STALE_ANCIENT_INTERVAL),
    ],
)
async def test_stale_recheck_cadence_is_based_on_latest_episode_age(monkeypatch, age_days, interval):
    bangumi = _bangumi(
        episodes=[_episode("停更番", NOW - timedelta(days=age_days))],
        last_episode_check_at=NOW - timedelta(seconds=interval - 60),
    )
    session = _FakeSession([bangumi])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()
    assert source.signal_calls == []

    bangumi.last_episode_check_at = NOW - timedelta(seconds=interval + 1)
    await scheduler.refresh_episodes()
    assert source.signal_calls == ["100"]
    assert bangumi.last_episode_check_at == NOW


@pytest.mark.asyncio
async def test_stale_batch_is_oldest_first_and_never_permanently_skips(monkeypatch):
    staleness = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(700 + i),
            episodes=[_episode(f"停更 {i}", OLD_PUBLISH, bangumi_id=i + 1)],
            last_episode_check_at=NOW - timedelta(days=i + 2),
        )
        for i in range(scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE + 2)
    ]
    session = _FakeSession(staleness)
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()
    await scheduler.refresh_episodes()

    oldest_first = [str(700 + i) for i in range(len(staleness) - 1, 1, -1)]
    remaining = ["701", "700"]
    assert source.signal_calls == [*oldest_first, *remaining]
    assert all(bangumi.last_episode_check_at == NOW for bangumi in staleness)


@pytest.mark.asyncio
async def test_covered_stale_and_uncovered_stale_keep_independent_budgets(monkeypatch):
    covered = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(8100 + i),
            episodes=[_episode(f"覆盖停更 {i}", OLD_PUBLISH, bangumi_id=i + 1)],
            source_updated_at=OLD_UPDATE,
            last_episode_check_at=NOW - timedelta(hours=25),
            seasons=[_season(2027, "冬")],
        )
        for i in range(scheduler._EPISODE_REFRESH_BATCH_SIZE)
    ]
    uncovered = [
        _bangumi(
            bangumi_id=100 + i,
            keyword=str(8200 + i),
            episodes=[_episode(f"未覆盖停更 {i}", OLD_PUBLISH, bangumi_id=100 + i)],
            source_updated_at=OLD_UPDATE,
            last_episode_check_at=NOW - timedelta(days=2),
        )
        for i in range(scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE)
    ]
    session = _FakeSession([*covered, *uncovered])
    source = _FakeSource(signal=BangumiUpdateSignal(updated_at=OLD_UPDATE), episodes=[])
    _setup(monkeypatch, session, source)
    scheduler.record_calendar_refresh_success("mikan", 2027, "冬", covered, refreshed_at=NOW)

    await scheduler.refresh_episodes()

    # 当前季覆盖停更番进入活跃 24h 兜底（占活跃预算 9），不消耗停更详情预算也不打详情信号。
    assert [keyword for keyword, _ in source.episode_calls] == [b.keyword for b in covered]
    assert source.signal_calls == [b.keyword for b in uncovered]
    assert len(source.episode_calls) == scheduler._EPISODE_REFRESH_BATCH_SIZE
    assert len(source.signal_calls) == scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE


@pytest.mark.asyncio
async def test_start_scheduler_registers_old_season_24h_job_and_runs_both_batches_on_startup(monkeypatch):
    events: list[str] = []
    jobs: dict[str, object] = {}

    class _FakeScheduler:
        def add_job(self, func, trigger, id, replace_existing=True):
            jobs[id] = trigger

        def start(self):
            events.append("start")

    async def fake_calendar():
        events.append("calendar")

    async def fake_old_seasons():
        events.append("old-seasons")

    monkeypatch.setattr(scheduler, "AsyncIOScheduler", _FakeScheduler)
    monkeypatch.setattr(scheduler, "scheduler", None)
    monkeypatch.setattr(scheduler.settings, "SCHEDULER_ENABLED", True)
    monkeypatch.setattr(scheduler, "refresh_bangumi_calendar", fake_calendar)
    monkeypatch.setattr(scheduler, "refresh_recent_old_seasons", fake_old_seasons)

    await scheduler.start_scheduler()

    assert jobs["refresh_bangumi_calendar"].interval == timedelta(hours=scheduler.settings.CALENDAR_REFRESH_INTERVAL)
    assert jobs["refresh_recent_old_seasons"].interval == timedelta(
        hours=scheduler._OLD_SEASONS_REFRESH_INTERVAL_HOURS
    )
    assert jobs["refresh_episodes"].interval == timedelta(hours=scheduler.settings.EPISODE_REFRESH_INTERVAL)
    assert events == ["start", "calendar", "old-seasons"]


def test_backfill_scheduling_requires_page3_has_more_and_incomplete_local_history():
    incomplete_page3 = EpisodePage(items=[], page=3, page_size=100, total=1000, has_more=True)

    fresh_no_episodes = _bangumi(episodes=[])
    assert scheduler._maybe_schedule_backfill(
        fresh_no_episodes, episodes_before=0, added=300, last_page=incomplete_page3
    )
    assert fresh_no_episodes.episode_backfill_next_page == 4

    partial_history = _bangumi(episodes=[_episode("已有", NOW - timedelta(days=1))])
    assert scheduler._maybe_schedule_backfill(
        partial_history, episodes_before=10, added=290, last_page=incomplete_page3
    )
    assert partial_history.episode_backfill_next_page == 4

    complete_history = _bangumi(episodes=[_episode("已有", NOW - timedelta(days=1))])
    assert not scheduler._maybe_schedule_backfill(
        complete_history,
        episodes_before=300,
        added=0,
        last_page=EpisodePage(items=[], page=3, page_size=100, total=300, has_more=True),
    )
    assert complete_history.episode_backfill_next_page is None

    no_more_pages = _bangumi()
    assert not scheduler._maybe_schedule_backfill(
        no_more_pages,
        episodes_before=0,
        added=200,
        last_page=EpisodePage(items=[], page=3, page_size=100, total=200, has_more=False),
    )
    assert not scheduler._maybe_schedule_backfill(
        no_more_pages,
        episodes_before=0,
        added=200,
        last_page=EpisodePage(items=[], page=2, page_size=100, total=200, has_more=True),
    )

    capped = _bangumi(episode_backfill_capped_total=6000)
    assert not scheduler._maybe_schedule_backfill(
        capped, episodes_before=0, added=300, last_page=incomplete_page3
    )
    assert capped.episode_backfill_next_page is None

    over_limit = _bangumi()
    assert scheduler._maybe_schedule_backfill(
        over_limit,
        episodes_before=0,
        added=300,
        last_page=EpisodePage(items=[], page=3, page_size=100, total=6000, has_more=True),
    )
    assert over_limit.episode_backfill_next_page == 4


@pytest.mark.asyncio
async def test_latest_sync_caps_at_three_pages_and_queues_backfill_for_next_round(monkeypatch):
    bangumi = _bangumi(
        episodes=[],
        episode_sync_pending_at=NEW_UPDATE,
        last_episode_check_at=NOW - timedelta(hours=2),
    )
    pages = {
        ("100", page): EpisodePage(
            items=[
                EpisodeInfo(
                    title=f"[A] 最新 {page}",
                    episode_number=page,
                    resource_id=str(page),
                    publish_time=NOW,
                )
            ],
            page=page,
            page_size=100,
            total=1000,
            has_more=True,
        )
        for page in (1, 2, 3)
    }
    source = _FakePagedSource(pages)
    session = _FakeSession([bangumi])
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.page_calls == [("100", 1, 100), ("100", 2, 100), ("100", 3, 100)]
    assert bangumi.episode_backfill_next_page == 4
    assert bangumi.episode_sync_pending_at is None
    assert len(session.added) == 3
    # 新排队的回填任务不在同一轮立即继续抓第 4 页。
    assert all(page != 4 for _, page, _ in source.page_calls)


@pytest.mark.asyncio
async def test_backfill_advances_cursor_dedupes_drifting_pages_and_preserves_existing_episode(monkeypatch):
    existing = _episode("[A] old", NOW - timedelta(days=1), episode_id=42)
    existing.torrent_url = "https://mikan.example/original.torrent"
    existing.magnet_url = "magnet:?xt=urn:btih:original"
    bangumi = _bangumi(
        episodes=[existing],
        last_episode_check_at=NOW,
        episode_backfill_next_page=4,
    )
    pages = {
        ("100", 4): EpisodePage(
            items=[
                EpisodeInfo(
                    title="[A] old",
                    episode_number=1,
                    torrent_url="https://mikan.example/changed.torrent",
                    magnet_url="magnet:?xt=urn:btih:changed",
                    resource_id="4-a",
                ),
                EpisodeInfo(title="[A] old", episode_number=1, resource_id="4-dup"),
                EpisodeInfo(
                    title="[A] ancient",
                    episode_number=2,
                    resource_id="4-b",
                    publish_time=datetime(2020, 1, 2, tzinfo=UTC),
                ),
            ],
            page=4,
            page_size=100,
            total=1000,
            has_more=True,
        ),
        # 模拟最新页滚动：上一页末尾的 ancient 漂移到第 5 页，产生重复标题。
        ("100", 5): EpisodePage(
            items=[
                EpisodeInfo(title="[A] ancient", episode_number=2, resource_id="5-a"),
                EpisodeInfo(
                    title="[A] older",
                    episode_number=3,
                    resource_id="5-b",
                    publish_time=datetime(2019, 1, 2, tzinfo=UTC),
                ),
            ],
            page=5,
            page_size=100,
            total=1000,
            has_more=False,
        ),
    }
    source = _FakePagedSource(pages)
    session = _FakeSession([bangumi])
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.page_calls == [("100", 4, 100)]
    assert bangumi.episode_backfill_next_page == 5
    assert existing.id == 42
    assert existing.torrent_url == "https://mikan.example/original.torrent"
    assert existing.magnet_url == "magnet:?xt=urn:btih:original"
    assert [ep.title for ep in session.added] == ["[A] ancient"]

    source2 = _FakePagedSource(pages)
    _setup(monkeypatch, session, source2)
    await scheduler.refresh_episodes()

    assert source2.page_calls == [("100", 5, 100)]
    assert bangumi.episode_backfill_next_page is None
    assert [ep.title for ep in session.added] == ["[A] ancient", "[A] older"]
    assert [ep.title for ep in bangumi.episodes].count("[A] ancient") == 1
    assert existing.torrent_url == "https://mikan.example/original.torrent"


@pytest.mark.asyncio
async def test_backfill_stops_when_has_more_is_false(monkeypatch):
    bangumi = _bangumi(
        episodes=[_episode("最新", NOW - timedelta(days=1))],
        last_episode_check_at=NOW,
        episode_backfill_next_page=4,
    )
    pages = {
        ("100", 4): EpisodePage(
            items=[EpisodeInfo(title="[A] 最后一页", episode_number=4, resource_id="4")],
            page=4,
            page_size=100,
            total=301,
            has_more=False,
        )
    }
    session = _FakeSession([bangumi])
    source = _FakePagedSource(pages)
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert bangumi.episode_backfill_next_page is None
    assert bangumi.episode_backfill_capped_total is None
    assert len(session.added) == 1


@pytest.mark.asyncio
async def test_backfill_caps_at_50_pages_records_total_limit_and_does_not_rearm(monkeypatch):
    bangumi = _bangumi(
        episodes=[_episode("最新", NOW - timedelta(days=1))],
        last_episode_check_at=NOW,
        episode_backfill_next_page=50,
    )
    pages = {
        ("100", 50): EpisodePage(
            items=[EpisodeInfo(title="[A] 第50页", episode_number=50, resource_id="50")],
            page=50,
            page_size=100,
            total=6000,
            has_more=True,
        )
    }
    session = _FakeSession([bangumi])
    source = _FakePagedSource(pages)
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.page_calls == [("100", 50, 100)]
    assert bangumi.episode_backfill_next_page is None
    assert bangumi.episode_backfill_capped_total == 6000
    assert not scheduler._maybe_schedule_backfill(
        bangumi,
        episodes_before=0,
        added=300,
        last_page=EpisodePage(items=[], page=3, page_size=100, total=6000, has_more=True),
    )
    assert bangumi.episode_backfill_next_page is None


@pytest.mark.asyncio
async def test_backfill_failure_keeps_cursor_for_next_round_retry(monkeypatch):
    bangumi = _bangumi(
        episodes=[_episode("最新", NOW - timedelta(days=1))],
        last_episode_check_at=NOW,
        episode_backfill_next_page=4,
    )
    session = _FakeSession([bangumi])
    source = _FakePagedSource(
        {
            ("100", 4): EpisodePage(
                items=[EpisodeInfo(title="[A] 第4页", episode_number=4, resource_id="4")],
                page=4,
                page_size=100,
                total=301,
                has_more=False,
            )
        },
        page_error=DataSourceError("蜜柑 API 请求失败（HTTP 503）"),
    )
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert bangumi.episode_backfill_next_page == 4
    assert session.rollbacks == 1
    assert session.commits == 0

    source.page_error = None
    await scheduler.refresh_episodes()

    assert bangumi.episode_backfill_next_page is None
    assert session.commits == 1


@pytest.mark.asyncio
async def test_backfill_separate_budget_processes_at_most_two_bangumi_pages_per_round(monkeypatch):
    bangumis = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(100 + i),
            episodes=[_episode(f"最新 {i}", NOW - timedelta(days=1), bangumi_id=i + 1)],
            last_episode_check_at=NOW,
            episode_backfill_next_page=4,
        )
        for i in range(5)
    ]
    pages = {
        (str(100 + i), 4): EpisodePage(
            items=[EpisodeInfo(title=f"[A] 旧集 {i}", episode_number=4, resource_id=f"{i}-4")],
            page=4,
            page_size=100,
            total=1000,
            has_more=True,
        )
        for i in range(5)
    }
    session = _FakeSession(bangumis)
    source = _FakePagedSource(pages)
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    assert source.page_calls == [("100", 4, 100), ("101", 4, 100)]
    assert [bangumi.episode_backfill_next_page for bangumi in bangumis] == [5, 5, 4, 4, 4]
    assert len(session.added) == 2


@pytest.mark.asyncio
async def test_worst_case_request_budget_does_not_exceed_previous_strategy(monkeypatch):
    pending = [
        _bangumi(
            bangumi_id=i + 1,
            keyword=str(2000 + i),
            episodes=[_episode(f"待同步 {i}", NOW - timedelta(days=1), bangumi_id=i + 1)],
            episode_sync_pending_at=NEW_UPDATE - timedelta(minutes=i),
            last_episode_check_at=NOW - timedelta(hours=2),
        )
        for i in range(scheduler._EPISODE_PENDING_BATCH_SIZE)
    ]
    active = [
        _bangumi(
            bangumi_id=100 + i,
            keyword=str(3000 + i),
            episodes=[_episode(f"活跃 {i}", NOW - timedelta(days=1), bangumi_id=100 + i)],
            last_episode_check_at=NOW - timedelta(hours=2),
            episode_check_interval=3600,
        )
        for i in range(scheduler._EPISODE_REFRESH_BATCH_SIZE)
    ]
    stale = [
        _bangumi(
            bangumi_id=200 + i,
            keyword=str(4000 + i),
            episodes=[_episode(f"停更 {i}", OLD_PUBLISH, bangumi_id=200 + i)],
            last_episode_check_at=NOW - timedelta(days=2),
        )
        for i in range(scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE)
    ]
    backfill = [
        _bangumi(
            bangumi_id=300 + i,
            keyword=str(5000 + i),
            episodes=[_episode(f"回填 {i}", NOW - timedelta(days=1), bangumi_id=300 + i)],
            last_episode_check_at=NOW,
            episode_backfill_next_page=4,
        )
        for i in range(scheduler._EPISODE_BACKFILL_BATCH_SIZE)
    ]

    pages: dict[tuple[str, int], EpisodePage] = {}
    full_fetch_keys = [b.keyword for b in (*pending, *active, *stale)]
    for key in full_fetch_keys:
        for page in (1, 2, 3):
            pages[(key, page)] = EpisodePage(
                items=[
                    EpisodeInfo(
                        title=f"[{key}] 第 {page} 页",
                        episode_number=page,
                        resource_id=f"{key}-{page}",
                        publish_time=NOW,
                    )
                ],
                page=page,
                page_size=100,
                total=1000,
                has_more=True,
            )
    for bangumi in backfill:
        pages[(bangumi.keyword, 4)] = EpisodePage(
            items=[EpisodeInfo(title=f"[{bangumi.keyword}] 旧集", episode_number=1, resource_id="4")],
            page=4,
            page_size=100,
            total=1000,
            has_more=True,
        )

    session = _FakeSession([*pending, *active, *stale, *backfill])
    source = _FakePagedSource(pages, signal=BangumiUpdateSignal(updated_at=NEW_UPDATE))
    _setup(monkeypatch, session, source)

    await scheduler.refresh_episodes()

    old_worst_case = 20 * scheduler._EPISODE_REFRESH_MAX_PAGE + scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE * (
        1 + scheduler._EPISODE_REFRESH_MAX_PAGE
    )
    assert old_worst_case == 100
    assert source.request_count == 99
    assert source.request_count <= old_worst_case
    assert len(source.signal_calls) == scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE
    assert len(source.page_calls) == (
        scheduler._EPISODE_PENDING_BATCH_SIZE * 3
        + scheduler._EPISODE_REFRESH_BATCH_SIZE * 3
        + scheduler._EPISODE_STALE_RECHECK_BATCH_SIZE * 3
        + scheduler._EPISODE_BACKFILL_PAGE_BUDGET
    )
    assert source.max_active == 1
    # 回填在所有正常追更之后执行，不与待同步/活跃/停更争抢优先级。
    assert source.call_order[-2:] == [("page", "5000", 4), ("page", "5001", 4)]
