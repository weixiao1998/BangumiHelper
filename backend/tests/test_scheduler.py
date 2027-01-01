"""剧集定时刷新：停更番低频轻量复查与幂等入库测试（不连数据库/上游）。"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.core import scheduler
from app.models.models import Bangumi, Episode
from app.services.data_sources.base import BangumiUpdateSignal, DataSourceError, EpisodeInfo

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
OLD_PUBLISH = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)  # 距今 32 天，> 15 天停更阈值
OLD_UPDATE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
NEW_UPDATE = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, bangumis: list[Bangumi]):
        self.bangumis = bangumis
        self.added: list[object] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, _stmt):
        return _FakeResult(self.bangumis)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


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

    async def fetch_bangumi_update_signal(self, bangumi_id: str):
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


def _bangumi(
    *,
    bangumi_id: int = 1,
    keyword: str = "100",
    episodes: list[Episode] | None = None,
    source_updated_at: datetime | None = OLD_UPDATE,
    last_episode_check_at: datetime | None = None,
    episode_check_interval: int | None = 3600,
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
    )
    bangumi.episodes = list(episodes if episodes is not None else [])
    return bangumi


def _episode(title: str, publish_time: datetime | None = OLD_PUBLISH) -> Episode:
    return Episode(
        bangumi_id=1,
        title=title,
        episode_number=1,
        publish_time=publish_time,
    )


def _setup(monkeypatch, session: _FakeSession, source: _FakeSource, *, now: datetime = NOW) -> None:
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
