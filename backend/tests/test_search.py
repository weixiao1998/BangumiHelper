"""搜索页双模式后端测试：字段映射、聚合去重、本地合并、降级与 ensure。"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.endpoints import bangumi as bangumi_endpoint
from app.core.system_config import SystemSettings
from app.models.models import Bangumi, BangumiSeason, User
from app.schemas.schemas import (
    BangumiEnsureRequest,
    BangumiSearchItem,
    BangumiSearchResponse,
    EpisodeSearchItem,
    EpisodeSearchResponse,
)
from app.services.data_sources.base import (
    BangumiInfo,
    BaseDataSource,
    DataSourceError,
    EpisodeInfo,
    EpisodeSearchPage,
)
from app.services.data_sources.mikan import MikanDataSource
from app.services.search_service import (
    TTLCache,
    UpstreamBangumiMatch,
    aggregate_bangumi_matches,
    build_bangumi_search_candidates,
    clear_detail_cache,
    dedupe_episodes,
    episode_info_to_item,
    fetch_upstream_bangumi_details,
    fetch_upstream_bangumi_matches,
)


@pytest.fixture(autouse=True)
def _clear_search_detail_cache():
    clear_detail_cache()
    yield
    clear_detail_cache()


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    """只实现搜索/ensure 需要的 AsyncSession 子集。"""

    def __init__(self, local_bangumis=None, subscribed_ids=None, existing_bangumis=None):
        self.local_bangumis = list(local_bangumis or [])
        self.subscribed_ids = list(subscribed_ids or [])
        self.existing_bangumis = list(existing_bangumis or [])
        self.added: list[object] = []
        self.seasons: list[BangumiSeason] = []
        self.commit_count = 0
        self.flush_count = 0
        self._new_bangumis: list[Bangumi] = []

    async def execute(self, stmt):
        text = str(stmt)
        if "FROM subscriptions" in text or "subscriptions.bangumi_id" in text:
            return _FakeResult(self.subscribed_ids)
        if "bangumi_seasons" in text:
            return _FakeResult(self.seasons)
        if "FROM bangumi" in text:
            rows = self.existing_bangumis or self.local_bangumis
            return _FakeResult(rows)
        raise AssertionError(f"unexpected query: {text}")

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, Bangumi) and obj.id is None:
            self._new_bangumis.append(obj)
        if isinstance(obj, Bangumi) and obj not in self.existing_bangumis:
            self.existing_bangumis.append(obj)

    def add_all(self, objs):
        for obj in objs:
            self.added.append(obj)
            if isinstance(obj, BangumiSeason):
                self.seasons.append(obj)

    async def flush(self):
        self.flush_count += 1
        next_id = max((item.id or 0 for item in self.existing_bangumis), default=0) + 1
        for bangumi in self._new_bangumis:
            if bangumi.id is None:
                bangumi.id = next_id
                next_id += 1
        self._new_bangumis.clear()

    async def commit(self):
        self.commit_count += 1


class _FakeSearchSource(BaseDataSource):
    def __init__(
        self,
        *,
        pages: dict[int, EpisodeSearchPage] | None = None,
        search_error: Exception | None = None,
        details: dict[str, BangumiInfo] | None = None,
        detail_error: Exception | None = None,
    ):
        super().__init__(SimpleNamespace(proxy=None))
        self.pages = pages or {}
        self.search_error = search_error
        self.details = details or {}
        self.detail_error = detail_error
        self.search_calls: list[tuple[str, int, int]] = []
        self.detail_calls: list[str] = []
        self.closed = False

    async def fetch_bangumi_calendar(self, year=None, season=None):
        return []

    async def fetch_single_bangumi(self, bangumi_id):
        self.detail_calls.append(bangumi_id)
        if self.detail_error is not None:
            raise self.detail_error
        return self.details.get(bangumi_id)

    async def fetch_episode_of_bangumi(self, bangumi_id, max_page=3):
        return []

    async def search_by_keyword(self, keyword, count=3):
        return []

    async def search_episodes(self, keyword, page=1, page_size=24):
        self.search_calls.append((keyword, page, page_size))
        if self.search_error is not None:
            raise self.search_error
        return self.pages.get(page, EpisodeSearchPage(items=[], total=0, page=page, page_size=page_size, has_more=False))

    async def close(self):
        self.closed = True


def _episode(
    resource_id: str,
    *,
    bangumi_id: str = "227",
    bangumi_title: str = "名侦探柯南",
    published_at: datetime | None = None,
    title: str | None = None,
) -> EpisodeInfo:
    return EpisodeInfo(
        title=title or f"[银弹][名侦探柯南][{resource_id}]",
        episode_number=1,
        magnet_url=f"magnet:?xt=urn:btih:{resource_id}",
        torrent_url=f"https://mikanani.me/Download/{resource_id}.torrent",
        file_size=234.6 * 1024**2,
        subtitle_group="银色子弹字幕组",
        publish_time=published_at or datetime(2026, 12, 26, 18, 19, tzinfo=UTC),
        resource_id=resource_id,
        hash=resource_id,
        bangumi_id=bangumi_id,
        bangumi_title=bangumi_title,
        subtitle_group_id="161",
        size_text="234.6MB",
    )


def _local_bangumi(
    local_id: int,
    *,
    name: str,
    keyword: str,
    update_time: str = "Sun",
    is_gray: bool | None = False,
    seasons: list[tuple[int, str]] | None = None,
) -> Bangumi:
    bangumi = Bangumi(
        id=local_id,
        name=name,
        keyword=keyword,
        cover=f"https://mikanani.me/images/Bangumi/{keyword}.jpg",
        update_time=update_time,
        data_source="mikan",
        subtitle_groups="161:银色子弹字幕组",
        start_date=datetime(1996, 1, 8, tzinfo=UTC),
        source_updated_at=datetime(2026, 12, 26, 18, 19, tzinfo=UTC),
        is_gray=is_gray,
    )
    bangumi.seasons = [
        BangumiSeason(bangumi_id=local_id, year=year, season=season)
        for year, season in (seasons or [(2026, "秋"), (2025, "夏")])
    ]
    return bangumi


@pytest.mark.asyncio
async def test_mikan_search_episodes_maps_real_fields_and_dedupes_page():
    source = MikanDataSource(SystemSettings(mikan_url="https://mikan.example"))
    payload = {
        "items": [
            {
                "id": 397833,
                "bangumiId": 227,
                "bangumiTitle": "名侦探柯南",
                "subtitleGroupId": 161,
                "subtitleGroupName": "银色子弹字幕组",
                "title": "[银色子弹字幕组][名侦探柯南][第1225集][1080P]",
                "hash": "467bb50b175a0747fe3761bd57c9f6983261a8b7",
                "size": "234.6MB",
                "publishedAt": "2026-12-26T18:19:00",
                "magnetUrl": "magnet:?xt=urn:btih:467bb50b",
                "torrentUrl": "http://mikanani.me/Download/467bb50b.torrent",
            },
            # 同一 hash 重复返回（不同 id）时只保留一条
            {
                "id": 397834,
                "bangumiId": 227,
                "bangumiTitle": "名侦探柯南",
                "subtitleGroupId": 161,
                "subtitleGroupName": "银色子弹字幕组",
                "title": "[银色子弹字幕组][名侦探柯南][第1225集][1080P]",
                "hash": "467bb50b175a0747fe3761bd57c9f6983261a8b7",
                "size": "234.6MB",
                "publishedAt": "2026-12-26T18:19:00",
                "magnetUrl": "magnet:?xt=urn:btih:467bb50b",
                "torrentUrl": "http://mikanani.me/Download/467bb50b.torrent",
            },
            {
                "id": 397835,
                "bangumiId": 227,
                "bangumiTitle": "名侦探柯南",
                "subtitleGroupName": "另一个字幕组",
                "title": "[另一个字幕组][名侦探柯南][第1225集]",
                "hash": "otherhash",
                "size": "342.9MB",
                "publishedAt": "2026-12-26T18:20:00",
                "magnetUrl": "magnet:?xt=urn:btih:otherhash",
                "torrentUrl": "http://mikanani.me/Download/otherhash.torrent",
            },
        ],
        "page": 2,
        "pageSize": 24,
        "total": 50,
        "hasMore": True,
    }
    source._get_json = AsyncMock(return_value=payload)

    result = await source.search_episodes("名侦探柯南", page=2, page_size=24)

    assert source._get_json.await_args.args == (
        "/search",
        {"q": "名侦探柯南", "page": 2, "pageSize": 24},
    )
    assert result.total == 50
    assert result.page == 2
    assert result.page_size == 24
    assert result.has_more is True
    assert len(result.items) == 2

    first = result.items[0]
    assert first.resource_id == "467bb50b175a0747fe3761bd57c9f6983261a8b7"
    assert first.hash == "467bb50b175a0747fe3761bd57c9f6983261a8b7"
    assert first.bangumi_id == "227"
    assert first.bangumi_title == "名侦探柯南"
    assert first.subtitle_group == "银色子弹字幕组"
    assert first.subtitle_group_id == "161"
    assert first.size_text == "234.6MB"
    assert first.file_size == pytest.approx(234.6 * 1024**2)
    # 蜜柑 API 是无偏移 UTC，必须按 UTC 直接解析，不能再按北京时间二次转换
    assert first.publish_time == datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    assert first.magnet_url == "magnet:?xt=urn:btih:467bb50b"
    assert first.torrent_url == "http://mikanani.me/Download/467bb50b.torrent"

    item = episode_info_to_item(first)
    assert isinstance(item, EpisodeSearchItem)
    assert item.id == first.hash
    assert item.size == "234.6MB"
    assert item.published_at == datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    assert item.bangumi_id == "227"
    assert item.bangumi_title == "名侦探柯南"
    assert item.subtitle_group == "银色子弹字幕组"


@pytest.mark.asyncio
async def test_mikan_search_episodes_has_more_fallback_when_api_omits_flag():
    source = MikanDataSource(SystemSettings(mikan_url="https://mikan.example"))
    source._get_json = AsyncMock(
        return_value={
            "items": [],
            "page": 1,
            "pageSize": 24,
            "total": 40,
        }
    )

    result = await source.search_episodes("JOJO", page=1, page_size=24)

    assert result.has_more is True
    assert result.total == 40


def test_dedupe_episodes_and_aggregate_by_bangumi_id():
    base = datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    episodes = [
        _episode("hash-a", bangumi_id="227", bangumi_title="名侦探柯南", published_at=base),
        # 与上一条 resource_id/hash 相同：必须去重，不重复计数
        _episode("hash-a", bangumi_id="227", bangumi_title="名侦探柯南", published_at=base),
        _episode(
            "hash-b",
            bangumi_id="227",
            bangumi_title="名侦探柯南",
            published_at=base + timedelta(hours=2),
        ),
        _episode(
            "hash-c",
            bangumi_id="999",
            bangumi_title="名侦探柯南 特别篇",
            published_at=base - timedelta(hours=5),
        ),
        _episode("hash-d", bangumi_id="", bangumi_title="缺少 bangumiId", published_at=base),
        _episode("hash-e", bangumi_id="0", bangumi_title="未关联番剧", published_at=base),
    ]

    assert [item.resource_id for item in dedupe_episodes(episodes)] == [
        "hash-a",
        "hash-b",
        "hash-c",
        "hash-d",
        "hash-e",
    ]

    matches = aggregate_bangumi_matches(episodes)
    assert set(matches) == {"227", "999"}
    assert matches["227"].title == "名侦探柯南"
    assert matches["227"].matched_episode_count == 2
    assert matches["227"].latest_match_at == base + timedelta(hours=2)
    assert matches["999"].matched_episode_count == 1
    assert matches["999"].title == "名侦探柯南 特别篇"


def test_build_bangumi_candidates_merges_local_and_sorts_exact_first():
    base = datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    local_227 = _local_bangumi(
        1,
        name="名侦探柯南",
        keyword="227",
        update_time="Sun",
        seasons=[(2026, "秋"), (2026, "夏"), (2026, "春")],
    )
    local_only = _local_bangumi(
        2,
        name="名侦探柯南 剧场版合集",
        keyword="500",
        update_time="Movie",
        seasons=[(2025, "冬")],
    )
    upstream_matches = {
        "227": UpstreamBangumiMatch(
            bangumi_id="227",
            title="名侦探柯南",
            matched_episode_count=2,
            latest_match_at=base,
        ),
        # 标题相关且更近，但不是精确匹配 → 必须排在精确匹配之后
        "999": UpstreamBangumiMatch(
            bangumi_id="999",
            title="名侦探柯南 特别篇",
            matched_episode_count=5,
            latest_match_at=base + timedelta(days=1),
        ),
    }
    detail_infos = {
        "999": BangumiInfo(
            name="名侦探柯南 特别篇",
            keyword="999",
            cover="https://mikan.example/999.jpg",
            update_time="OVA",
            data_source="mikan",
            seasons=[(2026, "冬")],
            start_date=datetime(2026, 1, 1, tzinfo=UTC),
            source_updated_at=base,
            is_gray=False,
        )
    }

    items = build_bangumi_search_candidates(
        "名侦探柯南",
        upstream_matches,
        [local_227, local_only],
        subscribed_ids={1},
        detail_infos=detail_infos,
    )

    # 按 bangumiId 去重：上游 227 与本地 keyword=227 只出现一张卡；本地独有结果也保留
    assert [item.bangumi_id for item in items] == ["227", "999", "500"]

    first = items[0]
    assert isinstance(first, BangumiSearchItem)
    assert first.local_id == 1
    assert first.in_library is True
    assert first.is_subscribed is True
    # 已有本地记录直接使用本地元数据，并暴露封面代理地址
    assert first.cover == "/api/bangumi/1/cover"
    assert first.type == "TV"
    assert first.update_time == "Sun"
    assert first.seasons == ["2026 秋", "2026 夏", "2026 春"]
    assert first.matched_episode_count == 2
    assert first.latest_match_at == base

    special = items[1]
    assert special.local_id is None
    assert special.in_library is False
    assert special.is_subscribed is False
    assert special.type == "OVA"
    assert special.update_time == "OVA"
    assert special.seasons == ["2026 冬"]
    assert special.cover == "https://mikan.example/999.jpg"
    assert special.matched_episode_count == 5

    local_only_item = items[2]
    assert local_only_item.local_id == 2
    assert local_only_item.in_library is True
    assert local_only_item.is_subscribed is False
    assert local_only_item.type == "Movie"
    assert local_only_item.matched_episode_count == 0
    assert local_only_item.latest_match_at is None


def test_build_bangumi_candidates_degrades_when_detail_missing_and_marks_unaired():
    base = datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    items = build_bangumi_search_candidates(
        "未知番剧",
        {
            "888": UpstreamBangumiMatch(
                bangumi_id="888",
                title="未知番剧",
                matched_episode_count=1,
                latest_match_at=base,
            )
        },
        [],
        subscribed_ids=set(),
        detail_infos={},
    )

    assert len(items) == 1
    assert items[0].bangumi_id == "888"
    assert items[0].name == "未知番剧"
    assert items[0].cover is None
    assert items[0].type is None
    assert items[0].update_time == "Unknown"
    assert items[0].seasons == []
    assert items[0].in_library is False
    assert items[0].matched_episode_count == 1
    assert items[0].is_unaired is False

    future = BangumiSearchItem(
        bangumi_id="889",
        name="未开播番剧",
        start_date=datetime(2099, 1, 1, tzinfo=UTC),
        is_gray=True,
    )
    assert future.is_unaired is True


def test_ttl_cache_expires_and_limits_size():
    now = [0.0]
    cache = TTLCache(ttl=10, max_size=2, clock=lambda: now[0])
    cache.set(("mikan", "1"), "one")
    cache.set(("mikan", "2"), "two")
    assert cache.get(("mikan", "1")) == "one"
    cache.set(("mikan", "3"), "three")
    assert cache.get(("mikan", "2")) is None
    assert cache.get(("mikan", "1")) == "one"
    assert cache.get(("mikan", "3")) == "three"

    now[0] = 11.0
    assert cache.get(("mikan", "1")) is None


def test_search_endpoint_openapi_declares_mode_default_and_page_size_cap():
    from app.main import app

    spec = app.openapi()
    params = {
        param["name"]: param
        for param in spec["paths"]["/api/bangumi/search"]["get"]["parameters"]
    }
    assert params["mode"]["schema"]["default"] == "episode"
    assert set(params["mode"]["schema"]["enum"]) == {"bangumi", "episode"}
    assert params["page_size"]["schema"]["default"] == 24
    assert params["page_size"]["schema"]["maximum"] == 30
    assert "/api/bangumi/ensure" in spec["paths"]


@pytest.mark.asyncio
async def test_fetch_upstream_matches_bounded_pages_and_has_more():
    episodes_page1 = [
        _episode(f"p1-{index}", bangumi_id=str(index), bangumi_title=f"番剧 {index}")
        for index in range(1, 4)
    ]
    episodes_page2 = [
        _episode(f"p2-{index}", bangumi_id="3", bangumi_title="番剧 3")
        for index in range(2)
    ]
    source = _FakeSearchSource(
        pages={
            1: EpisodeSearchPage(items=episodes_page1, total=200, page=1, page_size=100, has_more=True),
            2: EpisodeSearchPage(items=episodes_page2, total=200, page=2, page_size=100, has_more=True),
            3: EpisodeSearchPage(items=[_episode("p3")], total=200, page=3, page_size=100, has_more=False),
        }
    )

    matches, has_more = await fetch_upstream_bangumi_matches(source, "关键词")

    assert [call[1] for call in source.search_calls] == [1, 2]
    assert has_more is True
    assert set(matches) == {"1", "2", "3"}
    assert matches["3"].matched_episode_count == 3


@pytest.mark.asyncio
async def test_fetch_upstream_details_limits_concurrency_degrades_and_caches():
    calls: list[str] = []
    active = 0
    max_active = 0

    class _SlowSource(_FakeSearchSource):
        async def fetch_single_bangumi(self, bangumi_id):
            nonlocal active, max_active
            calls.append(bangumi_id)
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.02)
                if bangumi_id == "bad":
                    raise DataSourceError("上游 503")
                return BangumiInfo(
                    name=f"番剧 {bangumi_id}",
                    keyword=bangumi_id,
                    data_source="mikan",
                )
            finally:
                active -= 1

    source = _SlowSource()
    cache = TTLCache(ttl=60, max_size=16)

    details, failures = await fetch_upstream_bangumi_details(
        source,
        "mikan",
        ["good-1", "bad", "good-2", "good-3"],
        limit=3,
        concurrency=2,
        cache=cache,
    )

    assert set(details) == {"good-1", "good-2"}
    assert failures == 1
    assert max_active <= 2
    assert "good-3" not in calls
    assert cache.get(("mikan", "good-1")) is not None

    # 第二次请求命中缓存：成功项不再打上游；失败项不缓存，可重试
    calls.clear()
    details_again, failures_again = await fetch_upstream_bangumi_details(
        source,
        "mikan",
        ["good-1", "good-2", "bad"],
        limit=3,
        concurrency=2,
        cache=cache,
    )
    assert set(details_again) == {"good-1", "good-2"}
    assert failures_again == 1
    assert calls == ["bad"]


@pytest.mark.asyncio
async def test_bangumi_search_falls_back_to_local_when_upstream_fails(monkeypatch):
    local = _local_bangumi(1, name="名侦探柯南", keyword="227")
    session = _FakeSession(local_bangumis=[local], subscribed_ids=[1])
    source = _FakeSearchSource(search_error=DataSourceError("蜜柑超时"))
    monkeypatch.setattr(bangumi_endpoint, "get_data_source", AsyncMock(return_value=source))

    response = await bangumi_endpoint._search_bangumi_cards(
        "名侦探柯南",
        "mikan",
        session,
        User(id=1, username="u", email="u@example.com", hashed_password="x"),
    )

    assert isinstance(response, BangumiSearchResponse)
    assert [item.bangumi_id for item in response.items] == ["227"]
    assert response.items[0].is_subscribed is True
    assert response.warning is not None
    assert "本地" in response.warning
    assert source.closed is True


@pytest.mark.asyncio
async def test_bangumi_search_raises_when_upstream_and_local_both_fail(monkeypatch):
    session = _FakeSession(local_bangumis=[])
    source = _FakeSearchSource(search_error=DataSourceError("蜜柑 502"))
    monkeypatch.setattr(bangumi_endpoint, "get_data_source", AsyncMock(return_value=source))

    with pytest.raises(DataSourceError, match="蜜柑 502"):
        await bangumi_endpoint._search_bangumi_cards(
            "名侦探柯南",
            "mikan",
            session,
            User(id=1, username="u", email="u@example.com", hashed_password="x"),
        )
    assert source.closed is True


@pytest.mark.asyncio
async def test_bangumi_search_degrades_when_detail_fill_fails(monkeypatch):
    session = _FakeSession(local_bangumis=[])
    page = EpisodeSearchPage(
        items=[_episode("hash-a", bangumi_id="999", bangumi_title="未入库番剧")],
        total=1,
        page=1,
        page_size=100,
        has_more=False,
    )
    source = _FakeSearchSource(
        pages={1: page},
        detail_error=DataSourceError("详情接口失败"),
    )
    monkeypatch.setattr(bangumi_endpoint, "get_data_source", AsyncMock(return_value=source))

    response = await bangumi_endpoint._search_bangumi_cards(
        "未入库番剧",
        "mikan",
        session,
        User(id=1, username="u", email="u@example.com", hashed_password="x"),
    )

    assert len(response.items) == 1
    item = response.items[0]
    assert item.bangumi_id == "999"
    assert item.name == "未入库番剧"
    assert item.in_library is False
    assert item.matched_episode_count == 1
    assert item.cover is None
    assert response.warning is not None


@pytest.mark.asyncio
async def test_bangumi_search_truncates_at_24_and_marks_truncated(monkeypatch):
    session = _FakeSession(local_bangumis=[])
    episodes = [
        _episode(f"hash-{index}", bangumi_id=str(1000 + index), bangumi_title=f"相关番剧 {index}")
        for index in range(25)
    ]
    page = EpisodeSearchPage(items=episodes, total=25, page=1, page_size=100, has_more=False)
    source = _FakeSearchSource(pages={1: page}, details={})
    monkeypatch.setattr(bangumi_endpoint, "get_data_source", AsyncMock(return_value=source))

    response = await bangumi_endpoint._search_bangumi_cards(
        "相关番剧",
        "mikan",
        session,
        User(id=1, username="u", email="u@example.com", hashed_password="x"),
    )

    assert len(response.items) == 24
    assert response.total == 25
    assert response.truncated is True


@pytest.mark.asyncio
async def test_episode_search_response_envelope_and_dedupe(monkeypatch):
    episode = _episode("hash-a")
    page = EpisodeSearchPage(
        items=[episode, _episode("hash-a")],
        total=50,
        page=2,
        page_size=24,
        has_more=True,
    )
    source = _FakeSearchSource(pages={2: page})
    monkeypatch.setattr(bangumi_endpoint, "get_data_source", AsyncMock(return_value=source))

    response = await bangumi_endpoint._search_episode_resources("名侦探柯南", "mikan", 2, 24)

    assert isinstance(response, EpisodeSearchResponse)
    assert response.mode == "episode"
    assert response.page == 2
    assert response.page_size == 24
    assert response.total == 50
    assert response.has_more is True
    assert len(response.items) == 1
    assert response.items[0].bangumi_id == "227"
    assert response.items[0].bangumi_title == "名侦探柯南"
    assert response.items[0].subtitle_group == "银色子弹字幕组"
    assert response.items[0].size == "234.6MB"
    assert response.items[0].published_at == datetime(2026, 12, 26, 18, 19, tzinfo=UTC)
    assert source.closed is True


@pytest.mark.asyncio
async def test_ensure_bangumi_is_idempotent_and_creates_seasons():
    class _EnsureSource(_FakeSearchSource):
        async def fetch_single_bangumi(self, bangumi_id):
            return BangumiInfo(
                name="按需入库番剧",
                keyword=bangumi_id,
                cover="https://mikan.example/999.jpg",
                update_time="Fri",
                data_source="mikan",
                subtitle_groups="161:字幕组",
                seasons=[(2026, "秋"), (2027, "冬")],
                start_date=datetime(2026, 10, 1, tzinfo=UTC),
                source_updated_at=datetime(2026, 12, 26, 18, 19, tzinfo=UTC),
                is_gray=False,
            )

    source = _EnsureSource()
    session = _FakeSession()

    saved = await source.ensure_bangumi(session, "999")
    assert saved is not None
    assert saved.keyword == "999"
    assert saved.name == "按需入库番剧"
    assert saved.update_time == "Fri"
    assert saved.is_gray is False
    assert session.commit_count == 1
    assert session.flush_count == 1
    assert len([item for item in session.added if isinstance(item, Bangumi)]) == 1
    assert {(row.bangumi_id, row.year, row.season) for row in session.seasons} == {
        (saved.id, 2026, "秋"),
        (saved.id, 2027, "冬"),
    }

    saved_again = await source.ensure_bangumi(session, "999")
    assert saved_again is not None
    assert saved_again.id == saved.id
    # 再次 ensure 不重复插入番剧或季度关联
    assert len([item for item in session.added if isinstance(item, Bangumi)]) == 1
    assert len(session.seasons) == 2


@pytest.mark.asyncio
async def test_ensure_bangumi_returns_none_when_upstream_404():
    class _MissingSource(_FakeSearchSource):
        async def fetch_single_bangumi(self, bangumi_id):
            return None

    session = _FakeSession()
    saved = await _MissingSource().ensure_bangumi(session, "404404")
    assert saved is None
    assert session.commit_count == 0
    assert session.added == []


@pytest.mark.asyncio
async def test_ensure_endpoint_returns_existing_without_touching_upstream(monkeypatch):
    existing = _local_bangumi(7, name="已有番剧", keyword="227")
    existing.episodes = []
    session = _FakeSession(existing_bangumis=[existing])
    monkeypatch.setattr(
        bangumi_endpoint,
        "get_data_source",
        AsyncMock(side_effect=AssertionError("已有记录不应再请求上游")),
    )

    result = await bangumi_endpoint.ensure_bangumi(
        BangumiEnsureRequest(bangumi_id="227", data_source="mikan"),
        session=session,
        current_user=User(id=1, username="u", email="u@example.com", hashed_password="x"),
    )

    assert result is existing
    assert session.commit_count == 0
