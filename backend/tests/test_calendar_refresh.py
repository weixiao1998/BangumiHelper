"""管理员手动按年份/季度刷新番剧列表的接口测试（不连数据库/上游）。"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import bangumi as bangumi_endpoint
from app.core import scheduler
from app.core.scheduler import calendar_refresh_lock
from app.models.models import User
from app.services.data_sources.base import DataSourceError

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _reset_calendar_coverage():
    scheduler.clear_calendar_refresh_coverage()
    yield
    scheduler.clear_calendar_refresh_coverage()


def _user(*, is_admin: bool) -> User:
    return User(
        id=1,
        username="admin" if is_admin else "normal",
        email="user@example.com",
        hashed_password="x",
        is_active=True,
        is_admin=is_admin,
    )


class _FakeSource:
    def __init__(self, bangumi_list=None, exc: Exception | None = None):
        self.bangumi_list = bangumi_list if bangumi_list is not None else []
        self.exc = exc
        self.calls: list[tuple[int | None, str | None]] = []
        self.closed = 0

    async def fetch_and_save_bangumi(self, session, year=None, season=None):
        self.calls.append((year, season))
        if self.exc is not None:
            raise self.exc
        return self.bangumi_list

    async def close(self):
        self.closed += 1


class _SessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *args):
        return False


class _SeasonSource:
    def __init__(self, fail_seasons: set[tuple[int, str]] | None = None):
        self.fail_seasons = fail_seasons or set()
        self.calls: list[tuple[int | None, str | None]] = []
        self.closed = 0

    async def fetch_and_save_bangumi(self, session, year=None, season=None):
        self.calls.append((year, season))
        if (year, season) in self.fail_seasons:
            raise DataSourceError("蜜柑 API 请求失败（HTTP 503）")
        return [SimpleNamespace(keyword=f"{year}-{season}")]

    async def close(self):
        self.closed += 1


def _patch_scheduler_calendar(monkeypatch, source: _SeasonSource) -> None:
    async def fake_get_data_source(_name: str):
        return source

    monkeypatch.setattr(scheduler, "async_session_maker", lambda: _SessionContext())
    monkeypatch.setattr(scheduler, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "get_data_source", fake_get_data_source)
    monkeypatch.setattr(scheduler, "utc_now", lambda: NOW)
    monkeypatch.setattr(scheduler, "current_anime_season", lambda _now=None: (2027, "冬"))


def _patch_source(monkeypatch, source: _FakeSource) -> None:
    async def fake_get_data_source(name: str):
        assert name == "mikan"
        return source

    monkeypatch.setattr(bangumi_endpoint, "get_data_source", fake_get_data_source)
    monkeypatch.setattr(bangumi_endpoint, "get_available_data_sources", lambda: ["mikan"])
    monkeypatch.setattr(scheduler, "utc_now", lambda: NOW)


@pytest.mark.asyncio
async def test_admin_can_refresh_selected_year_and_season(monkeypatch):
    source = _FakeSource(bangumi_list=[SimpleNamespace(keyword="1"), SimpleNamespace(keyword="2")])
    _patch_source(monkeypatch, source)

    response = await bangumi_endpoint.refresh_bangumi_list(
        data_source="mikan",
        year=2027,
        season="冬",
        session=object(),
        current_user=_user(is_admin=True),
    )

    assert source.calls == [(2027, "冬")]
    assert source.closed == 1
    assert response.count == 2
    assert response.year == 2027
    assert response.season == "冬"
    assert "2027" in response.message and "2 部番剧" in response.message
    assert not calendar_refresh_lock.locked()
    coverage = scheduler._calendar_refresh_coverage[("mikan", 2027, "冬")]
    assert scheduler._coverage_is_fresh(coverage, NOW)
    assert coverage.keywords == {"1", "2"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("year", "season"),
    [
        (2027, None),
        (None, "冬"),
        (2027, "雨季"),
        (1800, "冬"),
        (2200, "冬"),
    ],
)
async def test_refresh_rejects_invalid_year_or_season(monkeypatch, year, season):
    source = _FakeSource()
    _patch_source(monkeypatch, source)

    with pytest.raises(HTTPException) as exc_info:
        await bangumi_endpoint.refresh_bangumi_list(
            data_source="mikan",
            year=year,
            season=season,
            session=object(),
            current_user=_user(is_admin=True),
        )

    assert exc_info.value.status_code == 400
    assert source.calls == []
    assert source.closed == 0
    assert not calendar_refresh_lock.locked()


@pytest.mark.asyncio
async def test_refresh_requires_admin_permission(monkeypatch):
    source = _FakeSource()
    _patch_source(monkeypatch, source)

    with pytest.raises(HTTPException) as exc_info:
        await bangumi_endpoint.refresh_bangumi_list(
            data_source="mikan",
            year=2027,
            season="冬",
            session=object(),
            current_user=_user(is_admin=False),
        )

    assert exc_info.value.status_code == 403
    assert source.calls == []
    assert source.closed == 0


@pytest.mark.asyncio
async def test_refresh_propagates_data_source_error_and_releases_lock(monkeypatch):
    # 先有一次成功覆盖，随后手动刷新失败必须使其失效，避免把失败误当成新鲜信号。
    scheduler.record_calendar_refresh_success(
        "mikan",
        2027,
        "冬",
        [SimpleNamespace(keyword="1")],
        refreshed_at=NOW - timedelta(hours=1),
    )
    source = _FakeSource(exc=DataSourceError("蜜柑 API 请求失败（HTTP 503）"))
    _patch_source(monkeypatch, source)

    with pytest.raises(DataSourceError, match="HTTP 503"):
        await bangumi_endpoint.refresh_bangumi_list(
            data_source="mikan",
            year=2027,
            season="冬",
            session=object(),
            current_user=_user(is_admin=True),
        )

    assert source.calls == [(2027, "冬")]
    assert source.closed == 1
    assert not calendar_refresh_lock.locked()
    assert not scheduler._coverage_is_fresh(scheduler._calendar_refresh_coverage[("mikan", 2027, "冬")], NOW)

    # 全局异常处理器把 DataSourceError 映射为 502
    from app.main import data_source_error_handler

    response = await data_source_error_handler(None, DataSourceError("蜜柑 API 请求失败（HTTP 503）"))
    assert response.status_code == 502


@pytest.mark.asyncio
async def test_refresh_returns_conflict_while_another_refresh_is_running(monkeypatch):
    source = _FakeSource()
    _patch_source(monkeypatch, source)

    await calendar_refresh_lock.acquire()
    try:
        with pytest.raises(HTTPException) as exc_info:
            await bangumi_endpoint.refresh_bangumi_list(
                data_source="mikan",
                year=2027,
                season="冬",
                session=object(),
                current_user=_user(is_admin=True),
            )
    finally:
        calendar_refresh_lock.release()

    assert exc_info.value.status_code == 409
    assert source.calls == []
    assert source.closed == 0
    assert not calendar_refresh_lock.locked()


@pytest.mark.asyncio
async def test_recent_old_seasons_refreshes_last_four_in_order_and_records_success(monkeypatch):
    source = _SeasonSource()
    _patch_scheduler_calendar(monkeypatch, source)

    await scheduler.refresh_recent_old_seasons()

    assert source.calls == [
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
        (2026, "冬"),
    ]
    assert source.closed == 4
    assert not calendar_refresh_lock.locked()
    for year, season in source.calls:
        coverage = scheduler._calendar_refresh_coverage[("mikan", year, season)]
        assert scheduler._coverage_is_fresh(coverage, NOW)
        assert coverage.keywords == {f"{year}-{season}"}


@pytest.mark.asyncio
async def test_failed_old_season_refresh_does_not_mark_fresh_and_continues_other_seasons(monkeypatch):
    # 上一次成功覆盖仍在 TTL 内，但本次刷新失败后必须立即失效。
    scheduler.record_calendar_refresh_success(
        "mikan",
        2026,
        "夏",
        [SimpleNamespace(keyword="old-scope")],
        refreshed_at=NOW - timedelta(hours=1),
    )
    source = _SeasonSource(fail_seasons={(2026, "夏")})
    _patch_scheduler_calendar(monkeypatch, source)

    await scheduler.refresh_recent_old_seasons()

    assert source.calls == [
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
        (2026, "冬"),
    ]
    assert not scheduler._coverage_is_fresh(
        scheduler._calendar_refresh_coverage[("mikan", 2026, "夏")], NOW
    )
    assert scheduler._coverage_is_fresh(
        scheduler._calendar_refresh_coverage[("mikan", 2026, "秋")], NOW
    )
    assert not calendar_refresh_lock.locked()


@pytest.mark.asyncio
async def test_automatic_old_season_refresh_waits_for_lock_instead_of_skipping(monkeypatch):
    source = _SeasonSource()
    _patch_scheduler_calendar(monkeypatch, source)
    # 测试按函数切换事件循环，给本测试独立一把锁，避免把模块级 Lock 绑定到旧循环。
    test_lock = asyncio.Lock()
    monkeypatch.setattr(scheduler, "calendar_refresh_lock", test_lock)

    await test_lock.acquire()
    try:
        task = asyncio.create_task(scheduler.refresh_recent_old_seasons())
        await asyncio.sleep(0)
        # 锁被当前季/手动刷新占用时，自动旧季任务排队等待，不会整轮跳过。
        assert source.calls == []
        assert not task.done()
    finally:
        test_lock.release()

    await task

    assert source.calls == [
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
        (2026, "冬"),
    ]
    assert not test_lock.locked()
