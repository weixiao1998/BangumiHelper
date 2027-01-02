"""订阅剧集只读接口测试：分页、分面、规则来源、归属校验与排序去重。"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.endpoints import subscription as subscription_endpoint
from app.api.endpoints.auth import get_current_active_user
from app.core.constants import FilterMode
from app.core.database import Base, get_async_session
from app.main import app
from app.models.models import Bangumi, BangumiFilter, Episode, Subscription, SubscriptionGroup, User
from app.schemas.schemas import SubscriptionEpisodesResponse


def _user(user_id: int = 1) -> User:
    return User(
        id=user_id,
        username=f"user{user_id}",
        email=f"user{user_id}@example.com",
        hashed_password="x",
        is_active=True,
        is_admin=False,
    )


def _group(**kwargs) -> SubscriptionGroup:
    base = {"id": 10, "user_id": 1, "name": "默认订阅组", "status": 1}
    base.update(kwargs)
    return SubscriptionGroup(**base)


def _sub_filter(**kwargs) -> BangumiFilter:
    base = {"id": 20, "user_id": 1, "subscription_id": 1, "bangumi_name": "测试番"}
    base.update(kwargs)
    return BangumiFilter(**base)


def _subscription(
    *,
    mode: str = FilterMode.INHERIT,
    group: SubscriptionGroup | None = None,
    sub_filter: BangumiFilter | None = None,
) -> Subscription:
    bangumi = Bangumi(id=5, name="测试番", keyword="test", subtitle_groups="100:组A,200:组B")
    sub = Subscription(
        id=1,
        user_id=1,
        group_id=10,
        bangumi_id=5,
        status=1,
        filter_mode=mode,
        bangumi=bangumi,
        group=group or _group(),
        filter=sub_filter,
    )
    return sub


def _episode(
    episode_id: int,
    *,
    title: str | None = None,
    subtitle_group: str | None = "组A",
    publish_time: datetime | None = None,
    episode_number: int = 1,
) -> Episode:
    return Episode(
        id=episode_id,
        bangumi_id=5,
        title=title or f"[组A] 测试番 - 第{episode_number}话 [1080p][简体]",
        episode_number=episode_number,
        torrent_url=f"https://example.com/{episode_id}.torrent",
        magnet_url=f"magnet:?xt=urn:btih:{episode_id}",
        file_size=300 * 1024 * 1024,
        subtitle_group=subtitle_group,
        publish_time=publish_time,
    )


def _episodes() -> list[Episode]:
    return [
        _episode(1, publish_time=datetime(2027, 1, 1, 10, 0, 0), episode_number=1),
        _episode(2, publish_time=datetime(2027, 1, 1, 12, 0, 0), episode_number=2),
        _episode(
            3,
            subtitle_group="组B",
            publish_time=datetime(2027, 1, 2, 9, 0, 0),
            title="[组B] 测试番 - 第3话 [1080p][繁体]",
            episode_number=3,
        ),
        _episode(
            4,
            subtitle_group="组B",
            publish_time=datetime(2027, 1, 2, 9, 0, 0),
            title="[组B] 测试番 - 第4话 [1080p][简体]",
            episode_number=4,
        ),
        _episode(
            5,
            subtitle_group=None,
            publish_time=None,
            title="[未知] 测试番 - 第5话 [720p]",
            episode_number=5,
        ),
    ]


def test_matched_and_all_scope_pagination_and_facets() -> None:
    group = _group(exclude_keywords="繁体")
    sub = _subscription(mode=FilterMode.INHERIT, group=group)
    episodes = _episodes()

    matched_page1 = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="matched", page=1, page_size=2
    )
    assert matched_page1.matched_total == 4
    assert matched_page1.all_total == 5
    assert matched_page1.total == 4
    assert matched_page1.has_more is True
    assert [item.id for item in matched_page1.items] == [4, 2]
    assert all(item.matches_rules for item in matched_page1.items)
    # 发布时间相同时按 id DESC
    assert matched_page1.items[0].published_at == datetime(2027, 1,2,9,0,0)

    matched_page2 = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="matched", page=2, page_size=2
    )
    assert matched_page2.total == 4
    assert matched_page2.has_more is False
    assert [item.id for item in matched_page2.items] == [1, 5]
    assert not (set(i.id for i in matched_page1.items) & set(i.id for i in matched_page2.items))

    all_page = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", page=1, page_size=10
    )
    assert all_page.total == 5
    assert all_page.has_more is False
    # 缺失发布时间排最后
    assert [item.id for item in all_page.items] == [4, 3, 2, 1, 5]
    by_id = {item.id: item for item in all_page.items}
    assert by_id[3].matches_rules is False
    assert by_id[4].matches_rules is True
    assert by_id[5].matches_rules is True

    facets = {facet.subtitle_group: facet for facet in all_page.subtitle_groups}
    assert set(facets) == {"组A", "组B", "未知字幕组"}
    assert (facets["组A"].total_count, facets["组A"].matched_count) == (2, 2)
    assert (facets["组B"].total_count, facets["组B"].matched_count) == (2, 1)
    assert (facets["未知字幕组"].total_count, facets["未知字幕组"].matched_count) == (1, 1)


def test_subtitle_group_filter_accepts_name_and_id() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group(exclude_keywords="繁体"))
    episodes = _episodes()

    by_name = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", subtitle_group="组B", page=1, page_size=10
    )
    assert [item.id for item in by_name.items] == [4, 3]
    assert by_name.total == 2
    assert by_name.matched_total == 4
    assert by_name.all_total == 5

    by_id = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="matched", subtitle_group="200", page=1, page_size=10
    )
    assert [item.id for item in by_id.items] == [4]
    assert by_id.total == 1

    by_full_id = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", subtitle_group="200:组B", page=1, page_size=10
    )
    assert [item.id for item in by_full_id.items] == [4, 3]
    assert by_full_id.total == 2

    unknown = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", subtitle_group="未知字幕组", page=1, page_size=10
    )
    assert [item.id for item in unknown.items] == [5]


def test_whitespace_and_blank_subtitle_groups_are_normalized_consistently() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    episodes = [
        _episode(1, subtitle_group="  组A  ", publish_time=datetime(2027, 1, 2, 11, 0, 0)),
        _episode(2, subtitle_group="   ", publish_time=datetime(2027, 1, 2, 10, 0, 0)),
        _episode(3, subtitle_group="", publish_time=datetime(2027, 1, 2, 9, 0, 0)),
        _episode(4, subtitle_group=None, publish_time=datetime(2027, 1, 2, 8, 0, 0)),
    ]

    response = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", page=1, page_size=10
    )
    by_id = {item.id: item for item in response.items}
    assert by_id[1].subtitle_group == "组A"
    assert by_id[2].subtitle_group is None
    assert by_id[3].subtitle_group is None
    assert by_id[4].subtitle_group is None

    facets = {facet.subtitle_group: facet for facet in response.subtitle_groups}
    assert set(facets) == {"组A", "未知字幕组"}
    assert facets["组A"].total_count == 1
    assert facets["未知字幕组"].total_count == 3

    filtered = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", subtitle_group=" 组A ", page=1, page_size=10
    )
    assert [item.id for item in filtered.items] == [1]
    assert filtered.items[0].subtitle_group == "组A"

    unknown = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", subtitle_group="未知字幕组", page=1, page_size=10
    )
    assert [item.id for item in unknown.items] == [2, 3, 4]
    assert all(item.subtitle_group is None for item in unknown.items)


def test_filter_mode_mapping_inherit_custom_none_and_stale_custom_ignored() -> None:
    group = _group(subtitle_groups="组A")
    stale_custom = _sub_filter(subtitle_groups="组B")
    episodes = _episodes()

    # inherit：使用组规则，旧的自定义规则不生效
    inherited = subscription_endpoint.build_subscription_episodes_response(
        _subscription(mode=FilterMode.INHERIT, group=group, sub_filter=stale_custom),
        episodes,
    )
    # subtitle_groups 过滤要求剧集有字幕组，未知字幕组不命中
    assert inherited.matched_total == 2
    assert {item.id for item in inherited.items} == {1, 2}

    # custom：使用订阅自身规则，组规则不参与
    custom = subscription_endpoint.build_subscription_episodes_response(
        _subscription(mode=FilterMode.CUSTOM, group=group, sub_filter=stale_custom),
        episodes,
    )
    assert custom.matched_total == 2
    assert {item.id for item in custom.items} == {3, 4}

    # none：无规则/空规则全部匹配
    none = subscription_endpoint.build_subscription_episodes_response(
        _subscription(mode=FilterMode.CUSTOM, group=_group(), sub_filter=_sub_filter()),
        episodes,
    )
    assert none.matched_total == 5
    assert all(item.matches_rules for item in none.items)


def test_duplicate_episode_ids_are_deduplicated() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    duplicate = _episode(9, publish_time=datetime(2027, 1, 3, 0, 0, 0))
    response = subscription_endpoint.build_subscription_episodes_response(
        sub,
        [duplicate, _episode(8, publish_time=datetime(2027, 1, 2, 0, 0, 0)), duplicate],
        scope="all",
    )
    assert [item.id for item in response.items] == [9, 8]
    assert response.total == 2
    assert response.all_total == 2
    assert response.matched_total == 2
    assert sum(facet.total_count for facet in response.subtitle_groups) == 2


def test_empty_episodes_returns_empty_payload() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    response = subscription_endpoint.build_subscription_episodes_response(sub, [])
    assert response.items == []
    assert response.total == 0
    assert response.matched_total == 0
    assert response.all_total == 0
    assert response.has_more is False
    assert response.subtitle_groups == []


def test_page_size_is_clamped_to_max_50() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    episodes = [_episode(i, publish_time=datetime(2027, 1, 1, 0, i % 60, 0)) for i in range(1, 71)]
    response = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", page=1, page_size=500
    )
    assert response.page_size == 50
    assert len(response.items) == 50
    assert response.has_more is True
    assert response.total == 70

    second = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", page=2, page_size=500
    )
    assert second.page_size == 50
    assert len(second.items) == 20
    assert second.has_more is False


def test_response_serializes_published_at_as_utc_z() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    response = subscription_endpoint.build_subscription_episodes_response(
        sub, [_episode(1, publish_time=datetime(2027, 1, 2, 9, 0, 0))], scope="all"
    )
    payload = response.model_dump(mode="json")
    assert payload["items"][0]["published_at"] == "2027-01-02T09:00:00Z"


def test_aware_non_utc_publish_time_normalized_to_utc_and_ordered() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    episodes = [
        # +08:00 的 17:00 == UTC 09:00，应排在 UTC 10:00 之后
        _episode(1, publish_time=datetime(2027, 1, 2, 17, 0, 0, tzinfo=timezone(timedelta(hours=8)))),
        _episode(2, publish_time=datetime(2027, 1, 2, 10, 0, 0)),
    ]
    response = subscription_endpoint.build_subscription_episodes_response(
        sub, episodes, scope="all", page=1, page_size=10
    )
    assert [item.id for item in response.items] == [2, 1]
    payload = response.model_dump(mode="json")
    assert payload["items"][0]["published_at"] == "2027-01-02T10:00:00Z"
    assert payload["items"][1]["published_at"] == "2027-01-02T09:00:00Z"


class _FakeResult:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row

    def scalars(self):
        return self

    def all(self):
        return list(self._row or [])


class _FakeEpisodeSession:
    def __init__(self, subscription: Subscription | None, episodes: list[Episode]):
        self.subscription = subscription
        self.episodes = episodes
        self.queries = 0

    async def execute(self, stmt):
        self.queries += 1
        text = str(stmt)
        if "FROM subscriptions" in text:
            return _FakeResult(self.subscription)
        if "FROM episodes" in text:
            return _FakeResult(self.episodes)
        raise AssertionError(f"unexpected query: {text}")


@pytest.mark.asyncio
async def test_endpoint_owner_can_read_episodes_and_other_user_gets_404() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group(exclude_keywords="繁体"))
    session = _FakeEpisodeSession(sub, _episodes())

    result = await subscription_endpoint.get_subscription_episodes(
        subscription_id=1,
        scope="all",
        subtitle_group=None,
        page=1,
        page_size=10,
        session=session,
        current_user=_user(1),
    )
    assert isinstance(result, SubscriptionEpisodesResponse)
    assert result.all_total == 5
    assert result.matched_total == 4
    assert session.queries == 2

    other_user_session = _FakeEpisodeSession(None, [])

    with pytest.raises(HTTPException) as exc_info:
        await subscription_endpoint.get_subscription_episodes(
            subscription_id=1,
            scope="matched",
            subtitle_group=None,
            page=1,
            page_size=10,
            session=other_user_session,
            current_user=_user(2),
        )
    assert exc_info.value.status_code == 404
    assert other_user_session.queries == 1


async def _asgi_request(method: str, path: str, query: dict[str, str] | None = None) -> tuple[int, object]:
    from urllib.parse import urlencode

    query_string = urlencode(query or {}).encode()
    status_code = 0
    body = bytearray()

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query_string,
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }
    await app(scope, receive, send)
    if not body:
        return status_code, None
    text = body.decode("utf-8")
    try:
        return status_code, json.loads(text)
    except json.JSONDecodeError:
        return status_code, text


@pytest.mark.asyncio
async def test_http_endpoint_rejects_page_size_over_50_and_non_owner() -> None:
    sub = _subscription(mode=FilterMode.INHERIT, group=_group())
    session = _FakeEpisodeSession(sub, _episodes())

    async def _override_session():
        return session

    async def _override_user():
        return _user(1)

    previous_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_async_session] = _override_session
    app.dependency_overrides[get_current_active_user] = _override_user
    try:
        for invalid_query in (
            {"page_size": "51"},
            {"page_size": "0"},
            {"page": "0"},
            {"scope": "invalid"},
        ):
            status_code, payload = await _asgi_request(
                "GET", "/api/subscriptions/1/episodes", invalid_query
            )
            assert status_code == 422, invalid_query
            assert payload is not None

        status_code, payload = await _asgi_request(
            "GET", "/api/subscriptions/1/episodes", {"page_size": "50"}
        )
        assert status_code == 200
        assert payload["page_size"] == 50
        assert payload["total"] == 5

        status_code, payload = await _asgi_request(
            "GET",
            "/api/subscriptions/1/episodes",
            {"scope": "all", "subtitle_group": "200:组B"},
        )
        assert status_code == 200
        assert [item["id"] for item in payload["items"]] == [4, 3]
        assert payload["total"] == 2

        status_code, payload = await _asgi_request(
            "GET", "/api/subscriptions/1/episodes", {"scope": "all", "page_size": "2", "page": "2"}
        )
        assert status_code == 200
        assert payload["page_size"] == 2
        assert payload["total"] == 5
        assert payload["has_more"] is True
        assert [item["id"] for item in payload["items"]] == [2, 1]
        assert payload["items"][0]["published_at"] == "2027-01-01T12:00:00Z"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

    # 归属校验：查询不到本人订阅即 404
    other_session = _FakeEpisodeSession(None, [])

    async def _override_other_session():
        return other_session

    async def _override_other_user():
        return _user(2)

    app.dependency_overrides[get_async_session] = _override_other_session
    app.dependency_overrides[get_current_active_user] = _override_other_user
    try:
        status_code, payload = await _asgi_request("GET", "/api/subscriptions/1/episodes")
        assert status_code == 404
        assert payload["detail"] == "订阅不存在"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.mark.asyncio
async def test_http_endpoint_requires_auth() -> None:
    previous_overrides = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    try:
        status_code, payload = await _asgi_request("GET", "/api/subscriptions/1/episodes")
        assert status_code == 401
        assert payload is not None
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.fixture
async def sqlite_session_factory(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'subscription_episodes.db'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_real_session(factory) -> dict[str, int]:
    async with factory() as session:
        owner = User(
            username="owner",
            email="owner@example.com",
            hashed_password="x",
            is_active=True,
            is_admin=False,
        )
        other = User(
            username="other",
            email="other@example.com",
            hashed_password="x",
            is_active=True,
            is_admin=False,
        )
        session.add_all([owner, other])
        await session.flush()

        group = SubscriptionGroup(user_id=owner.id, name="默认订阅组", status=1)
        bangumi = Bangumi(
            name="真实会话番剧",
            keyword="real-session-test",
            subtitle_groups="100:组A,200:组B",
        )
        session.add_all([group, bangumi])
        await session.flush()

        subscription = Subscription(
            user_id=owner.id,
            group_id=group.id,
            bangumi_id=bangumi.id,
            status=1,
            filter_mode=FilterMode.INHERIT,
        )
        session.add(subscription)
        await session.flush()

        session.add_all(
            [
                Episode(
                    bangumi_id=bangumi.id,
                    title="[  组A  ] 第 02 话",
                    episode_number=2,
                    subtitle_group="  组A  ",
                    publish_time=datetime(2027, 1, 2, 12, 0, 0),
                ),
                Episode(
                    bangumi_id=bangumi.id,
                    title="[组A] 第 01 话",
                    episode_number=1,
                    subtitle_group="组A",
                    publish_time=datetime(2027, 1, 1, 12, 0, 0),
                ),
                Episode(
                    bangumi_id=bangumi.id,
                    title="[未知] 第 03 话",
                    episode_number=3,
                    subtitle_group="   ",
                    publish_time=datetime(2027, 1, 3, 12, 0, 0),
                ),
            ]
        )
        await session.commit()
        return {
            "owner_id": owner.id,
            "other_id": other.id,
            "subscription_id": subscription.id,
        }


@pytest.mark.asyncio
async def test_real_async_session_permission_404_and_normalized_items(sqlite_session_factory) -> None:
    ids = await _seed_real_session(sqlite_session_factory)
    owner = User(id=ids["owner_id"], username="owner", email="owner@example.com", hashed_password="x")
    other = User(id=ids["other_id"], username="other", email="other@example.com", hashed_password="x")

    async with sqlite_session_factory() as session:
        result = await subscription_endpoint.get_subscription_episodes(
            subscription_id=ids["subscription_id"],
            scope="all",
            subtitle_group=None,
            page=1,
            page_size=10,
            session=session,
            current_user=owner,
        )
    assert isinstance(result, SubscriptionEpisodesResponse)
    assert result.all_total == 3
    assert result.matched_total == 3
    assert [item.title for item in result.items] == [
        "[未知] 第 03 话",
        "[  组A  ] 第 02 话",
        "[组A] 第 01 话",
    ]
    assert result.items[0].subtitle_group is None
    assert result.items[1].subtitle_group == "组A"
    facets = {facet.subtitle_group: facet for facet in result.subtitle_groups}
    assert facets["组A"].total_count == 2
    assert facets["未知字幕组"].total_count == 1

    # 非所有者查询返回 404（真实 AsyncSession 下按 user_id 过滤）
    async with sqlite_session_factory() as session:
        with pytest.raises(HTTPException) as exc_info:
            await subscription_endpoint.get_subscription_episodes(
                subscription_id=ids["subscription_id"],
                scope="matched",
                subtitle_group=None,
                page=1,
                page_size=10,
                session=session,
                current_user=other,
            )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_real_async_session_http_owner_and_non_owner_404(sqlite_session_factory) -> None:
    ids = await _seed_real_session(sqlite_session_factory)
    owner = User(id=ids["owner_id"], username="owner", email="owner@example.com", hashed_password="x")
    other = User(id=ids["other_id"], username="other", email="other@example.com", hashed_password="x")

    async def _override_session():
        async with sqlite_session_factory() as session:
            yield session

    previous_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_async_session] = _override_session
    try:
        async def _override_owner():
            return owner

        app.dependency_overrides[get_current_active_user] = _override_owner
        status_code, payload = await _asgi_request(
            "GET",
            f"/api/subscriptions/{ids['subscription_id']}/episodes",
            {"scope": "all", "subtitle_group": "100:组A"},
        )
        assert status_code == 200
        assert [item["title"] for item in payload["items"]] == [
            "[  组A  ] 第 02 话",
            "[组A] 第 01 话",
        ]
        assert all(item["subtitle_group"] == "组A" for item in payload["items"])

        async def _override_other():
            return other

        app.dependency_overrides[get_current_active_user] = _override_other
        status_code, payload = await _asgi_request(
            "GET", f"/api/subscriptions/{ids['subscription_id']}/episodes"
        )
        assert status_code == 404
        assert payload["detail"] == "订阅不存在"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
