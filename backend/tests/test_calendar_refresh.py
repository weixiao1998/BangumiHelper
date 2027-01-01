"""管理员手动按年份/季度刷新番剧列表的接口测试（不连数据库/上游）。"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import bangumi as bangumi_endpoint
from app.core.scheduler import calendar_refresh_lock
from app.models.models import User
from app.services.data_sources.base import DataSourceError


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


def _patch_source(monkeypatch, source: _FakeSource) -> None:
    async def fake_get_data_source(name: str):
        assert name == "mikan"
        return source

    monkeypatch.setattr(bangumi_endpoint, "get_data_source", fake_get_data_source)
    monkeypatch.setattr(bangumi_endpoint, "get_available_data_sources", lambda: ["mikan"])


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
