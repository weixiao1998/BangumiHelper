from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.core.system_config import SystemSettings
from app.services.data_sources.base import DataSourceError
from app.services.data_sources.mikan import (
    MAX_CALENDAR_PAGES,
    MAX_EPISODE_PAGES,
    MikanDataSource,
    map_update_time,
    parse_episode_number,
    parse_size_bytes,
)


def test_parse_episode_number_bracket():
    assert parse_episode_number("[01] 某番剧") == 1
    assert parse_episode_number("[12v3] 某番剧") == 12
    assert parse_episode_number("[24 END] 某番剧") == 24


def test_parse_episode_number_chinese():
    assert parse_episode_number("某番剧 第2话") == 2
    assert parse_episode_number("某番剧 第12集") == 12


def test_parse_episode_number_ep_pattern():
    assert parse_episode_number("某番剧 EP03") == 3
    assert parse_episode_number("某番剧 EP9") == 9


def test_parse_episode_number_season_ep():
    assert parse_episode_number("某番剧 S2E05") == 5


def test_parse_episode_number_no_match():
    assert parse_episode_number("某番剧 无编号标题") == 0


def test_parse_episode_number_fallback_digits():
    # 无明确模式时回退到 2-3 位数字
    assert parse_episode_number("某番剧 128") == 128


def test_map_update_time_by_type_and_weekday():
    assert map_update_time("TV", "星期日") == "Sun"
    assert map_update_time("TV", "星期五") == "Fri"
    # 蜜柑 API 的剧场版 dayOfWeek 仍是星期日，但必须按 type 归到 Movie 分组
    assert map_update_time("剧场版", "星期日") == "Movie"
    assert map_update_time("OVA", "星期一") == "OVA"
    assert map_update_time("WEB", "星期五") == "WEB"
    assert map_update_time("TV", "未知") == "Unknown"


def test_parse_size_bytes():
    assert parse_size_bytes("9.6GB") == pytest.approx(9.6 * 1024**3)
    assert parse_size_bytes("234.8MB") == pytest.approx(234.8 * 1024**2)
    assert parse_size_bytes("1.5 GiB") == pytest.approx(1.5 * 1024**3)
    assert parse_size_bytes(None) is None
    assert parse_size_bytes("") is None


def _make_source() -> MikanDataSource:
    return MikanDataSource(SystemSettings(mikan_url="https://mikan.example/"))


def test_mikan_api_base_follows_runtime_mikan_url():
    source = _make_source()
    assert source.base_url == "https://mikan.example"
    assert source.api_base_url == "https://mikan.example/api/v1"

    mirror = MikanDataSource(SystemSettings(mikan_url="https://mirror.example/api/v1/"))
    assert mirror.base_url == "https://mirror.example"
    assert mirror.api_base_url == "https://mirror.example/api/v1"


def _calendar_item(bangumi_id: int, **overrides) -> dict:
    item = {
        "id": bangumi_id,
        "title": f"番剧 {bangumi_id}",
        "type": "TV",
        "dayOfWeek": "星期日",
        "coverUrl": f"/images/Bangumi/{bangumi_id}.jpg",
        "startDate": "2026-11-06T04:00:00",
        "updatedAt": "2027-01-01T12:10:00",
        "seasons": [{"year": 2027, "season": "冬"}],
    }
    item.update(overrides)
    return item


@pytest.mark.asyncio
async def test_calendar_uses_api_v1_maps_fields_and_full_seasons():
    source = _make_source()
    payload = {
        "items": [
            _calendar_item(
                4129,
                title="恶魔纹章",
                seasons=[{"year": 2027, "season": "冬"}, {"year": 2026, "season": "秋"}],
            ),
            _calendar_item(
                4133,
                title="剧场版",
                type="剧场版",
                dayOfWeek="星期日",
                updatedAt=None,
                seasons=[{"year": 2027, "season": "冬"}],
            ),
            _calendar_item(
                4147,
                title="OVA",
                type="OVA",
                dayOfWeek="星期一",
                updatedAt=None,
                seasons=[{"year": 2027, "season": "冬"}],
            ),
            _calendar_item(
                4146,
                title="WEB 番剧",
                type="WEB",
                dayOfWeek="星期五",
                coverUrl="https://cdn.example/web.jpg",
                startDate="2026-08-07T00:00:00",
                updatedAt=None,
                seasons=[{"year": 2027, "season": "冬"}],
            ),
        ],
        "page": 1,
        "pageSize": 100,
        "total": 4,
        "hasMore": False,
    }
    source._get_json = AsyncMock(return_value=payload)

    result = await source.fetch_bangumi_calendar(2027, "冬")
    by_id = {item.keyword: item for item in result}

    assert len(result) == 4
    assert source._get_json.await_args.args == (
        "/bangumi",
        {"year": 2027, "season": "冬", "page": 1, "pageSize": 100},
    )
    assert source._get_json.await_args.kwargs == {}

    tv = by_id["4129"]
    assert tv.name == "恶魔纹章"
    assert tv.cover == "https://mikan.example/images/Bangumi/4129.jpg"
    assert tv.update_time == "Sun"
    assert tv.seasons == [(2027, "冬"), (2026, "秋")]
    assert tv.start_date == datetime(2026, 11, 6, 4, 0, tzinfo=UTC)
    assert tv.source_updated_at == datetime(2027, 1, 1, 12, 10, tzinfo=UTC)
    assert tv.is_gray is False
    assert tv.data_source == "mikan"

    assert by_id["4133"].update_time == "Movie"
    assert by_id["4133"].is_gray is True
    assert by_id["4133"].source_updated_at is None
    assert by_id["4147"].update_time == "OVA"
    assert by_id["4146"].update_time == "WEB"
    assert by_id["4146"].cover == "https://cdn.example/web.jpg"
    assert by_id["4146"].is_gray is True


@pytest.mark.asyncio
async def test_calendar_paginates_follows_has_more_and_deduplicates_ids():
    source = _make_source()
    pages = {
        1: {
            "items": [_calendar_item(1), _calendar_item(2)],
            "page": 1,
            "pageSize": 100,
            "total": 3,
            "hasMore": True,
        },
        2: {
            "items": [_calendar_item(2), _calendar_item(3)],
            "page": 2,
            "pageSize": 100,
            "total": 3,
            "hasMore": False,
        },
    }

    async def fake_get_json(path, params=None, **kwargs):
        assert path == "/bangumi"
        assert params["pageSize"] == 100
        return pages[params["page"]]

    source._get_json = AsyncMock(side_effect=fake_get_json)
    result = await source.fetch_bangumi_calendar(2027, "冬")

    assert [item.keyword for item in result] == ["1", "2", "3"]
    assert [call.args[1]["page"] for call in source._get_json.await_args_list] == [1, 2]


@pytest.mark.asyncio
async def test_calendar_pagination_stops_at_hard_page_cap():
    source = _make_source()

    async def fake_get_json(path, params=None, **kwargs):
        assert path == "/bangumi"
        page = params["page"]
        return {
            "items": [_calendar_item(1000 + page)],
            "page": page,
            "pageSize": 100,
            "total": 9999,
            "hasMore": True,
        }

    source._get_json = AsyncMock(side_effect=fake_get_json)
    result = await source.fetch_bangumi_calendar()

    assert MAX_CALENDAR_PAGES == 20
    assert source._get_json.await_count == MAX_CALENDAR_PAGES
    assert len(result) == MAX_CALENDAR_PAGES
    assert [call.args[1]["page"] for call in source._get_json.await_args_list] == list(
        range(1, MAX_CALENDAR_PAGES + 1)
    )


@pytest.mark.asyncio
async def test_calendar_fallback_years_when_api_omits_seasons():
    source = _make_source()
    item = _calendar_item(999)
    item.pop("seasons")
    source._get_json = AsyncMock(
        return_value={"items": [item], "page": 1, "pageSize": 100, "total": 1, "hasMore": False}
    )

    result = await source.fetch_bangumi_calendar(2027, "冬")
    assert result[0].seasons == [(2027, "冬")]


@pytest.mark.asyncio
async def test_single_bangumi_maps_detail_subtitle_groups_and_utc_times():
    source = _make_source()
    detail = {
        "id": 3887,
        "title": "飙马野郎 JOJO的奇妙冒险 第一赛段",
        "type": "TV",
        "dayOfWeek": "星期四",
        "coverUrl": "/images/Bangumi/202603/712cede8.jpg",
        "startDate": "2026-03-19T03:00:00",
        "updatedAt": "2026-12-21T12:09:00",
        "description": "简介",
        "seasons": [
            {"year": 2026, "season": "秋"},
            {"year": 2026, "season": "夏"},
        ],
        "subtitleGroups": [
            {"id": 203, "name": "桜都字幕组"},
            {"id": 370, "name": "LoliHouse"},
        ],
    }
    source._get_json = AsyncMock(return_value=detail)

    info = await source.fetch_single_bangumi("3887")

    assert info is not None
    assert source._get_json.await_args.args == ("/bangumi/3887",)
    assert source._get_json.await_args.kwargs == {"allow_404": True}
    assert info.name == detail["title"]
    assert info.keyword == "3887"
    assert info.cover == "https://mikan.example/images/Bangumi/202603/712cede8.jpg"
    assert info.update_time == "Thu"
    assert info.description == "简介"
    assert info.subtitle_groups == "203:桜都字幕组,370:LoliHouse"
    assert info.seasons == [(2026, "秋"), (2026, "夏")]
    # API 时间无偏移字符串按 UTC 解释，不做北京时间 -8 小时转换
    assert info.start_date == datetime(2026, 3, 19, 3, 0, tzinfo=UTC)
    assert info.source_updated_at == datetime(2026, 12, 21, 12, 9, tzinfo=UTC)
    assert info.is_gray is False


@pytest.mark.asyncio
async def test_update_signal_uses_detail_updated_at_without_fetching_episode_list():
    source = _make_source()
    detail = _calendar_item(3887, updatedAt="2027-01-01T12:10:00")
    source._get_json = AsyncMock(return_value=detail)

    signal = await source.fetch_bangumi_update_signal("3887")

    assert signal is not None
    assert signal.updated_at == datetime(2027, 1, 1, 12, 10, tzinfo=UTC)
    assert source._get_json.await_count == 1
    assert source._get_json.await_args.args == ("/bangumi/3887",)
    assert source._get_json.await_args.kwargs == {"allow_404": True}


@pytest.mark.asyncio
async def test_updated_at_with_microseconds_is_normalized_to_mysql_datetime_second():
    source = _make_source()
    payload = {
        "items": [
            _calendar_item(
                4129,
                updatedAt="2027-01-01T12:10:00.999999",
            )
        ],
        "page": 1,
        "pageSize": 100,
        "total": 1,
        "hasMore": False,
    }
    source._get_json = AsyncMock(return_value=payload)

    result = await source.fetch_bangumi_calendar(2027, "冬")

    assert result[0].source_updated_at == datetime(2027, 1, 1, 12, 10, 0, tzinfo=UTC)
    detail = _calendar_item(4129, updatedAt="2027-01-01T12:10:00.123456")
    source._get_json = AsyncMock(return_value=detail)
    signal = await source.fetch_bangumi_update_signal("4129")
    assert signal is not None
    assert signal.updated_at == datetime(2027, 1, 1, 12, 10, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_single_bangumi_404_returns_none():
    source = _make_source()
    source._session = _FakeSession(_FakeResponse(status=404, body="not found"))

    assert await source.fetch_single_bangumi("99999999") is None


@pytest.mark.asyncio
async def test_episodes_paginate_and_map_fields_with_utc_time():
    source = _make_source()
    pages = {
        1: {
            "items": [
                {
                    "id": 1,
                    "title": "[LoliHouse] 番剧 01 [1080p]",
                    "subtitleGroupName": "LoliHouse",
                    "publishedAt": "2026-12-21T12:09:00",
                    "size": "9.6GB",
                    "magnetUrl": "magnet:?xt=urn:btih:1",
                    "torrentUrl": "http://mikanani.me/Download/1.torrent",
                }
            ],
            "page": 1,
            "pageSize": 100,
            "total": 2,
            "hasMore": True,
        },
        2: {
            "items": [
                {
                    "id": 2,
                    "title": "[Other] 番剧 02 [1080p]",
                    "subtitleGroupName": "Other",
                    "publishedAt": "2026-12-21T13:09:00",
                    "size": "234.8MB",
                    "magnetUrl": None,
                    "torrentUrl": "http://mikanani.me/Download/2.torrent",
                }
            ],
            "page": 2,
            "pageSize": 100,
            "total": 2,
            "hasMore": False,
        },
    }

    async def fake_get_json(path, params=None, **kwargs):
        assert path == "/bangumi/3887/episodes"
        return pages[params["page"]]

    source._get_json = AsyncMock(side_effect=fake_get_json)
    episodes = await source.fetch_episode_of_bangumi("3887", max_page=3)

    assert len(episodes) == 2
    assert [call.args[1]["page"] for call in source._get_json.await_args_list] == [1, 2]
    assert all(call.args[1]["pageSize"] == 100 for call in source._get_json.await_args_list)
    first = episodes[0]
    assert first.title == "[LoliHouse] 番剧 01 [1080p]"
    assert first.episode_number == 1
    assert first.subtitle_group == "LoliHouse"
    assert first.publish_time == datetime(2026, 12, 21, 12, 9, tzinfo=UTC)
    assert first.file_size == pytest.approx(9.6 * 1024**3)
    assert first.magnet_url == "magnet:?xt=urn:btih:1"
    assert first.torrent_url == "http://mikanani.me/Download/1.torrent"


@pytest.mark.asyncio
async def test_episodes_respects_max_page():
    source = _make_source()
    source._get_json = AsyncMock(
        return_value={
            "items": [{"id": 1, "title": "[A] 番剧 01"}],
            "page": 1,
            "pageSize": 100,
            "total": 200,
            "hasMore": True,
        }
    )

    episodes = await source.fetch_episode_of_bangumi("3887", max_page=1)
    assert len(episodes) == 1
    assert source._get_json.await_count == 1
    assert source._get_json.await_args.args[1]["page"] == 1


@pytest.mark.asyncio
async def test_episode_page_returns_has_more_total_with_single_request():
    source = _make_source()
    source._get_json = AsyncMock(
        return_value={
            "items": [
                {
                    "id": 401,
                    "hash": "abc401",
                    "title": "[A] 长番 401",
                    "publishedAt": "2021-01-01T00:00:00",
                }
            ],
            "page": 4,
            "pageSize": 100,
            "total": 1200,
            "hasMore": True,
        }
    )

    page = await source.fetch_episode_page("3887", page=4)

    assert source._get_json.await_args.args == (
        "/bangumi/3887/episodes",
        {"page": 4, "pageSize": 100},
    )
    assert source._get_json.await_count == 1
    assert page.page == 4
    assert page.page_size == 100
    assert page.total == 1200
    assert page.has_more is True
    assert [item.title for item in page.items] == ["[A] 长番 401"]
    assert page.items[0].resource_id == "abc401"


@pytest.mark.asyncio
async def test_episode_page_clamps_requested_page_and_derives_has_more_without_flag():
    source = _make_source()
    source._get_json = AsyncMock(
        return_value={
            "items": [{"id": 1, "title": "[A] 番剧 01"}],
            "page": 999,
            "pageSize": 100,
            "total": 6000,
        }
    )

    page = await source.fetch_episode_page("3887", page=999, page_size=500)

    assert source._get_json.await_args.args == (
        "/bangumi/3887/episodes",
        {"page": MAX_EPISODE_PAGES, "pageSize": 100},
    )
    # 游标按请求页号推进，即使上游 page 字段异常也不会错位。
    assert page.page == MAX_EPISODE_PAGES
    assert page.total == 6000
    assert page.has_more is True


@pytest.mark.asyncio
async def test_episode_pagination_is_clamped_to_hard_limit():
    source = _make_source()

    async def fake_get_json(path, params=None, **kwargs):
        assert path == "/bangumi/3887/episodes"
        page = params["page"]
        return {
            "items": [{"id": page, "title": f"[A] 番剧 {page:02d}"}],
            "page": page,
            "pageSize": 100,
            "total": 9999,
            "hasMore": True,
        }

    source._get_json = AsyncMock(side_effect=fake_get_json)
    episodes = await source.fetch_episode_of_bangumi("3887", max_page=999)

    assert MAX_EPISODE_PAGES == 50
    assert source._get_json.await_count == MAX_EPISODE_PAGES
    assert len(episodes) == MAX_EPISODE_PAGES

    # 小于 1 的 max_page 也收敛到至少 1 页，而不是变成无界或 0 次请求
    clamped_source = _make_source()
    clamped_source._get_json = AsyncMock(side_effect=fake_get_json)
    await clamped_source.fetch_episode_of_bangumi("3887", max_page=0)
    assert clamped_source._get_json.await_count == 1


@pytest.mark.asyncio
async def test_search_uses_api_first_page_100_and_maps_fields():
    source = _make_source()
    payload = {
        "items": [
            {
                "title": "[桜都字幕组] JOJO [01][1080P]",
                "subtitleGroupName": "桜都字幕组",
                "publishedAt": "2026-12-21T12:09:00",
                "size": "9.6GB",
                "magnetUrl": "magnet:?xt=urn:btih:abc",
                "torrentUrl": "http://mikanani.me/Download/1.torrent",
            }
        ],
        "page": 1,
        "pageSize": 100,
        "total": 884,
        "hasMore": True,
    }
    source._get_json = AsyncMock(return_value=payload)

    episodes = await source.search_by_keyword("JOJO", count=3)

    assert source._get_json.await_args.args == (
        "/search",
        {"q": "JOJO", "page": 1, "pageSize": 100},
    )
    assert len(episodes) == 1
    episode = episodes[0]
    assert episode.episode_number == 1
    assert episode.subtitle_group == "桜都字幕组"
    assert episode.publish_time == datetime(2026, 12, 21, 12, 9, tzinfo=UTC)
    assert episode.file_size == pytest.approx(9.6 * 1024**3)
    assert episode.magnet_url == "magnet:?xt=urn:btih:abc"
    assert episode.torrent_url == "http://mikanani.me/Download/1.torrent"


@pytest.mark.asyncio
async def test_api_network_and_status_errors_raise_data_source_error():
    source = _make_source()
    source._session = _FakeSession(_FakeResponse(status=503, body="upstream unavailable"))
    with pytest.raises(DataSourceError, match="HTTP 503"):
        await source.search_by_keyword("JOJO")

    source._session = _FakeSession(_FakeResponse(enter_exc=TimeoutError("timed out")))
    with pytest.raises(DataSourceError, match="网络请求失败"):
        await source.search_by_keyword("JOJO")

    source._session = _FakeSession(_FakeResponse(json_exc=ValueError("bad json")))
    with pytest.raises(DataSourceError, match="不是有效 JSON"):
        await source.search_by_keyword("JOJO")


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        payload: dict | None = None,
        body: str = "",
        enter_exc: Exception | None = None,
        json_exc: Exception | None = None,
    ):
        self.status = status
        self.payload = payload
        self.body = body
        self.enter_exc = enter_exc
        self.json_exc = json_exc

    async def __aenter__(self):
        if self.enter_exc is not None:
            raise self.enter_exc
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self) -> str:
        return self.body

    async def json(self, content_type=None):
        if self.json_exc is not None:
            raise self.json_exc
        return self.payload


class _FakeSession:
    closed = False

    def __init__(self, response: _FakeResponse):
        self.response = response
        self.calls: list[tuple[str, dict | None]] = []

    def get(self, url: str, params: dict | None = None):
        self.calls.append((url, params))
        return self.response
