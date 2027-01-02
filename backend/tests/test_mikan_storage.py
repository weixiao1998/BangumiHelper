"""蜜柑 API v1 的完整 seasons 幂等入库、灰色状态与旧数据兼容测试（不连数据库）。"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.models import Bangumi, BangumiSeason
from app.schemas.schemas import BangumiListResponse
from app.services.data_sources.base import (
    BangumiInfo,
    BaseDataSource,
    normalize_season_entries,
)


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    """只实现 fetch_and_save_bangumi 需要的 AsyncSession 子集。"""

    def __init__(self, bangumis=None, seasons=None):
        self.bangumis = list(bangumis or [])
        self.seasons = list(seasons or [])
        self.queries: list[str] = []
        self.added: list[object] = []
        self.commit_count = 0
        self.flush_count = 0
        self._new_bangumis: list[Bangumi] = []

    async def execute(self, stmt):
        text = str(stmt)
        self.queries.append(text)
        if "bangumi_seasons" in text:
            return _FakeResult(self.seasons)
        if "FROM bangumi" in text:
            return _FakeResult(self.bangumis)
        raise AssertionError(f"unexpected query: {text}")

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, Bangumi) and obj.id is None:
            self._new_bangumis.append(obj)

    def add_all(self, objs):
        for obj in objs:
            self.added.append(obj)
            if isinstance(obj, BangumiSeason):
                self.seasons.append(obj)

    async def flush(self):
        self.flush_count += 1
        next_id = max((item.id or 0 for item in [*self.bangumis, *self._new_bangumis]), default=0) + 1
        for bangumi in self._new_bangumis:
            if bangumi.id is None:
                bangumi.id = next_id
                next_id += 1
            self.bangumis.append(bangumi)
        self._new_bangumis.clear()

    async def commit(self):
        self.commit_count += 1


class _DummySource(BaseDataSource):
    def __init__(self, infos: list[BangumiInfo]):
        super().__init__(SimpleNamespace(proxy=None))
        self.infos = infos

    async def fetch_bangumi_calendar(self, year=None, season=None):
        return self.infos

    async def fetch_single_bangumi(self, bangumi_id):
        return None

    async def fetch_episode_of_bangumi(self, bangumi_id, max_page=3):
        return []

    async def search_by_keyword(self, keyword, count=3):
        return []


def test_normalize_season_entries_dedupes_and_supports_dict_or_tuple():
    assert normalize_season_entries(
        [
            {"year": 2027, "season": "冬"},
            {"year": 2026, "season": "秋"},
            {"year": 2027, "season": "冬"},
            (2025, "春"),
            {"year": "bad", "season": "夏"},
            {"year": 2025, "season": ""},
        ]
    ) == [(2027, "冬"), (2026, "秋"), (2025, "春")]
    assert normalize_season_entries(None, 2027, "冬") == [(2027, "冬")]
    assert normalize_season_entries([], None, None) == []


@pytest.mark.asyncio
async def test_fetch_and_save_batches_lookups_upserts_full_seasons_without_deleting():
    existing = Bangumi(
        id=1,
        name="旧标题",
        keyword="100",
        update_time="Mon",
        data_source="mikan",
        status=0,
    )
    existing_season = BangumiSeason(id=1, bangumi_id=1, year=2026, season="秋")
    session = _FakeSession(bangumis=[existing], seasons=[existing_season])

    start = datetime(2026, 11, 6, 4, 0, tzinfo=UTC)
    updated = datetime(2027, 1, 1, 12, 10, tzinfo=UTC)
    infos = [
        BangumiInfo(
            name="新标题",
            keyword="100",
            cover="https://mikan.example/a.jpg",
            update_time="Sun",
            data_source="mikan",
            description="简介",
            seasons=[(2027, "冬"), (2026, "秋"), (2027, "冬")],
            start_date=start,
            source_updated_at=updated,
            is_gray=False,
        ),
        BangumiInfo(
            name="新番",
            keyword="200",
            update_time="WEB",
            data_source="mikan",
            seasons=[(2027, "冬")],
            start_date=None,
            source_updated_at=None,
            is_gray=True,
        ),
        # 数据源没给完整 seasons 时回退到单个 year/season（兼容旧调用）
        BangumiInfo(
            name="回退番",
            keyword="300",
            update_time="Movie",
            data_source="mikan",
            year=2026,
            season="春",
        ),
    ]
    source = _DummySource(infos)

    await source.fetch_and_save_bangumi(session, year=2027, season="冬")

    # 只预查一次 bangumi + 一次 bangumi_seasons，绝无逐条 N+1
    assert len(session.queries) == 2
    assert session.commit_count == 1
    assert session.flush_count == 1

    # 已存在番剧更新元信息与灰卡状态
    assert existing.name == "新标题"
    assert existing.cover == "https://mikan.example/a.jpg"
    assert existing.update_time == "Sun"
    assert existing.description == "简介"
    assert existing.start_date == start
    assert existing.source_updated_at == updated
    assert existing.is_gray is False

    # 新番（含 WEB）完整入库并保留 is_gray=True（updatedAt 为空）
    by_keyword = {item.keyword: item for item in session.bangumis}
    assert set(by_keyword) == {"100", "200", "300"}
    assert by_keyword["200"].update_time == "WEB"
    assert by_keyword["200"].is_gray is True
    assert by_keyword["200"].source_updated_at is None
    assert by_keyword["300"].update_time == "Movie"

    # 完整 seasons 幂等 upsert：已有 (1,2026,秋) 不重复；重复输入去重；旧关联不删除
    season_keys = [(row.bangumi_id, row.year, row.season) for row in session.seasons]
    assert season_keys.count((1, 2026, "秋")) == 1
    assert set(season_keys) == {
        (1, 2026, "秋"),
        (1, 2027, "冬"),
        (by_keyword["200"].id, 2027, "冬"),
        (by_keyword["300"].id, 2026, "春"),
    }
    assert len(session.seasons) == 4

    # 第二次刷新：同一状态再次幂等执行，不应新增任何关联或番剧
    second_session = _FakeSession(bangumis=list(session.bangumis), seasons=list(session.seasons))
    await source.fetch_and_save_bangumi(second_session, year=2027, season="冬")
    assert second_session.flush_count == 0
    assert not any(isinstance(obj, BangumiSeason) for obj in second_session.added)
    assert len(second_session.seasons) == 4


@pytest.mark.asyncio
async def test_fetch_and_save_explicitly_clears_resource_time_when_api_updated_at_is_null():
    existing = Bangumi(
        id=1,
        name="旧番",
        keyword="100",
        update_time="Mon",
        data_source="mikan",
        status=0,
        start_date=datetime(2026, 1, 1, 0, 0),
        source_updated_at=datetime(2026, 1, 2, 0, 0),
        is_gray=False,
    )
    session = _FakeSession(bangumis=[existing], seasons=[])
    source = _DummySource(
        [
            BangumiInfo(
                name="旧番",
                keyword="100",
                update_time="WEB",
                data_source="mikan",
                seasons=[(2027, "冬")],
                start_date=datetime(2026, 1, 1, 0, 0),
                source_updated_at=None,
                is_gray=True,
            )
        ]
    )

    await source.fetch_and_save_bangumi(session, year=2027, season="冬")
    assert existing.is_gray is True
    assert existing.source_updated_at is None
    assert existing.start_date == datetime(2026, 1, 1, 0, 0)


@pytest.mark.asyncio
async def test_fetch_and_save_clears_start_date_when_upstream_clears_it():
    existing = Bangumi(
        id=1,
        name="旧番",
        keyword="100",
        update_time="Mon",
        data_source="mikan",
        status=0,
        start_date=datetime(2026, 1, 1, 0, 0),
        source_updated_at=datetime(2026, 1, 2, 0, 0),
        is_gray=False,
    )
    existing.seasons = []
    session = _FakeSession(bangumis=[existing], seasons=[])
    source = _DummySource(
        [
            BangumiInfo(
                name="旧番",
                keyword="100",
                update_time="WEB",
                data_source="mikan",
                seasons=[(2027, "冬")],
                start_date=None,
                source_updated_at=None,
                is_gray=True,
            )
        ]
    )

    await source.fetch_and_save_bangumi(session, year=2027, season="冬")
    assert existing.start_date is None
    assert existing.is_gray is True
    assert existing.source_updated_at is None
    response = BangumiListResponse.model_validate(existing)
    assert response.start_date is None
    assert response.is_unaired is False


@pytest.mark.asyncio
async def test_fetch_and_save_marks_episode_pending_for_new_first_signal_and_changed_updated_at():
    old = datetime(2026, 12, 1, 12, 0)
    first_signal = datetime(2027, 1, 2, 9, 0, tzinfo=UTC)
    changed_newer = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    new_bangumi_signal = datetime(2027, 1, 2, 11, 0, tzinfo=UTC)

    existing_first_signal = Bangumi(
        id=1,
        name="首次信号",
        keyword="100",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=None,
        is_gray=True,
        episode_sync_pending_at=None,
    )
    existing_changed = Bangumi(
        id=2,
        name="时间变化",
        keyword="200",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=old,
        is_gray=False,
        episode_sync_pending_at=None,
    )
    existing_unchanged = Bangumi(
        id=3,
        name="时间不变",
        keyword="300",
        update_time="Mon",
        status=0,
        data_source="mikan",
        # 模拟 MySQL 读出的 naive UTC 与数据源 aware UTC 表示同一时刻。
        source_updated_at=datetime(2026, 12, 1, 12, 0),
        is_gray=False,
        episode_sync_pending_at=None,
    )
    existing_legacy_signal = Bangumi(
        id=4,
        name="旧数据首次信号",
        keyword="250",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=None,
        is_gray=None,
        episode_sync_pending_at=None,
    )
    session = _FakeSession(
        bangumis=[existing_first_signal, existing_changed, existing_unchanged, existing_legacy_signal],
        seasons=[],
    )
    source = _DummySource(
        [
            BangumiInfo(
                name="首次信号",
                keyword="100",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=first_signal,
                is_gray=False,
                seasons=[(2027, "冬")],
            ),
            BangumiInfo(
                name="时间变化",
                keyword="200",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=changed_newer,
                is_gray=False,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="时间不变",
                keyword="300",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=old.replace(tzinfo=UTC),
                is_gray=False,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="旧数据首次信号",
                keyword="250",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=first_signal,
                # 旧数据源未提供灰卡状态，但明确给了非空 updatedAt。
                is_gray=None,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="新番有信号",
                keyword="400",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=new_bangumi_signal,
                is_gray=False,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="新番无信号",
                keyword="500",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=None,
                is_gray=True,
                seasons=[(2020, "冬")],
            ),
        ]
    )

    await source.fetch_and_save_bangumi(session, year=2020, season="冬")

    assert existing_first_signal.source_updated_at == first_signal
    assert existing_first_signal.episode_sync_pending_at == first_signal
    assert existing_changed.source_updated_at == changed_newer
    assert existing_changed.episode_sync_pending_at == changed_newer
    assert existing_unchanged.source_updated_at == old.replace(tzinfo=UTC)
    assert existing_unchanged.episode_sync_pending_at is None
    assert existing_legacy_signal.source_updated_at == first_signal
    assert existing_legacy_signal.episode_sync_pending_at == first_signal
    assert existing_legacy_signal.is_gray is None

    by_keyword = {item.keyword: item for item in session.bangumis}
    assert by_keyword["400"].episode_sync_pending_at == new_bangumi_signal
    assert by_keyword["500"].episode_sync_pending_at is None
    assert by_keyword["500"].is_gray is True


@pytest.mark.asyncio
async def test_fetch_and_save_preserves_pending_unchanged_and_clears_when_updated_at_is_null():
    old = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    later_pending = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)

    unchanged_pending = Bangumi(
        id=1,
        name="未消费标记",
        keyword="100",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=old,
        is_gray=False,
        episode_sync_pending_at=later_pending,
    )
    cleared = Bangumi(
        id=2,
        name="清空 updatedAt",
        keyword="200",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=old,
        is_gray=False,
        episode_sync_pending_at=old,
    )
    newer_pending = Bangumi(
        id=3,
        name="保持最新优先级",
        keyword="300",
        update_time="Mon",
        status=0,
        data_source="mikan",
        source_updated_at=old,
        is_gray=False,
        episode_sync_pending_at=later_pending,
    )
    session = _FakeSession(bangumis=[unchanged_pending, cleared, newer_pending], seasons=[])
    source = _DummySource(
        [
            BangumiInfo(
                name="未消费标记",
                keyword="100",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=old,
                is_gray=False,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="清空 updatedAt",
                keyword="200",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=None,
                is_gray=True,
                seasons=[(2020, "冬")],
            ),
            BangumiInfo(
                name="保持最新优先级",
                keyword="300",
                update_time="Mon",
                data_source="mikan",
                source_updated_at=old + timedelta(hours=1),
                is_gray=False,
                seasons=[(2020, "冬")],
            ),
        ]
    )

    await source.fetch_and_save_bangumi(session, year=2020, season="冬")

    # 未变化不重复标记，但已有待同步标记不会被误清；新变化也不会降低已有优先级。
    assert unchanged_pending.episode_sync_pending_at == later_pending
    assert newer_pending.episode_sync_pending_at == later_pending
    assert newer_pending.source_updated_at == old + timedelta(hours=1)
    # 上游明确清空 updatedAt 时撤销待同步，同时保留 source_updated_at 的 None 语义。
    assert cleared.source_updated_at is None
    assert cleared.is_gray is True
    assert cleared.episode_sync_pending_at is None


@pytest.mark.asyncio
async def test_historical_season_batch_refresh_queues_all_changed_bangumi_without_touching_response_shape():
    old = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
    existing = [
        Bangumi(
            id=i + 1,
            name=f"历史番 {i}",
            keyword=str(1000 + i),
            update_time="Mon",
            status=0,
            data_source="mikan",
            source_updated_at=old,
            is_gray=False,
            episode_sync_pending_at=None,
        )
        for i in range(12)
    ]
    infos = [
        BangumiInfo(
            name=f"历史番 {i}",
            keyword=str(1000 + i),
            update_time="Mon",
            data_source="mikan",
            source_updated_at=datetime(2025, 1, 2, 0, i, tzinfo=UTC),
            is_gray=False,
            seasons=[(2020, "冬")],
        )
        for i in range(12)
    ]
    session = _FakeSession(bangumis=existing, seasons=[])
    source = _DummySource(infos)

    saved = await source.fetch_and_save_bangumi(session, year=2020, season="冬")

    assert len(saved) == 12
    assert [item.keyword for item in saved] == [str(1000 + i) for i in range(12)]
    assert all(bangumi.episode_sync_pending_at == bangumi.source_updated_at for bangumi in existing)
    # 内部调度字段不进入现有公开 Bangumi 响应模型。
    payload = BangumiListResponse.model_validate(existing[0]).model_dump()
    assert "episode_sync_pending_at" not in payload
    assert "episode_backfill_next_page" not in payload


@pytest.mark.asyncio
async def test_updated_at_second_normalization_prevents_repeated_pending_after_mysql_datetime_roundtrip():
    whole_second = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    existing = Bangumi(
        id=1,
        name="秒级番剧",
        keyword="100",
        update_time="Mon",
        status=0,
        data_source="mikan",
        # 模拟 MySQL DATETIME(0) 读出的 naive 整秒值；上游下次仍可能带微秒。
        source_updated_at=whole_second.replace(tzinfo=None),
        is_gray=False,
        episode_sync_pending_at=None,
    )
    session = _FakeSession(bangumis=[existing], seasons=[])
    source = _DummySource(
        [
            BangumiInfo(
                name="秒级番剧",
                keyword="100",
                update_time="Mon",
                data_source="mikan",
                # 模拟上游带微秒、但 MySQL DATETIME(0) 已存成整秒后的下一次刷新。
                source_updated_at=datetime(2027, 1, 2, 10, 0, 0, 999999, tzinfo=UTC),
                is_gray=False,
                seasons=[(2020, "冬")],
            )
        ]
    )

    await source.fetch_and_save_bangumi(session, year=2020, season="冬")
    assert existing.source_updated_at == whole_second
    assert existing.episode_sync_pending_at is None

    # 同一秒内不同微秒不会每小时重复标 pending 或占满待同步预算。
    source.infos[0].source_updated_at = datetime(2027, 1, 2, 10, 0, 0, 123456, tzinfo=UTC)
    await source.fetch_and_save_bangumi(session, year=2020, season="冬")
    assert existing.source_updated_at == whole_second
    assert existing.episode_sync_pending_at is None

    # 只有真正跨秒的新变化才写整秒 pending。
    next_second = datetime(2027, 1, 2, 10, 0, 1, tzinfo=UTC)
    source.infos[0].source_updated_at = datetime(2027, 1, 2, 10, 0, 1, 987654, tzinfo=UTC)
    await source.fetch_and_save_bangumi(session, year=2020, season="冬")
    assert existing.source_updated_at == next_second
    assert existing.episode_sync_pending_at == next_second


def test_legacy_bangumi_data_without_air_fields_is_not_gray_and_compatible():
    legacy = Bangumi(
        id=1,
        name="旧番",
        keyword="1",
        update_time="Mon",
        status=0,
        data_source="mikan",
    )
    # 既有数据库迁移后新字段为 NULL；这里模拟已加载的空 seasons 关系。
    legacy.seasons = []
    response = BangumiListResponse.model_validate(legacy)

    assert response.start_date is None
    assert response.source_updated_at is None
    assert response.is_gray is None
    assert response.is_unaired is False
    assert response.model_dump()["is_unaired"] is False
    assert response.model_dump().keys().isdisjoint(
        {"episode_sync_pending_at", "episode_backfill_next_page", "episode_backfill_capped_total"}
    )

    # 数据库列必须允许为空，兼容迁移前的既有数据
    for column_name in (
        "start_date",
        "source_updated_at",
        "is_gray",
        "episode_sync_pending_at",
        "episode_backfill_next_page",
        "episode_backfill_capped_total",
    ):
        assert Bangumi.__table__.c[column_name].nullable is True


def test_gray_and_unaired_status_fields_in_api_output():
    future = Bangumi(
        id=2,
        name="未开播 WEB",
        keyword="2",
        update_time="WEB",
        status=0,
        data_source="mikan",
        start_date=datetime(2099, 1, 1, 0, 0),
        source_updated_at=None,
        is_gray=True,
    )
    future.seasons = []
    future_response = BangumiListResponse.model_validate(future)
    payload = future_response.model_dump()
    json_payload = future_response.model_dump(mode="json")
    assert payload["update_time"] == "WEB"
    assert payload["is_gray"] is True
    assert payload["is_unaired"] is True
    assert payload["source_updated_at"] is None
    assert payload["start_date"] is not None
    # naive UTC 时间在 JSON 响应中必须显式带 Z 标记，避免外部消费方误读为本地时间
    assert json_payload["start_date"] == "2099-01-01T00:00:00Z"
    assert json_payload["source_updated_at"] is None

    aired = Bangumi(
        id=3,
        name="已开播",
        keyword="3",
        update_time="Sun",
        status=0,
        data_source="mikan",
        start_date=datetime(2020, 1, 1, 0, 0),
        source_updated_at=datetime(2027, 1, 1, 0, 0),
        is_gray=False,
    )
    aired.seasons = []
    aired_response = BangumiListResponse.model_validate(aired)
    aired_payload = aired_response.model_dump()
    aired_json = aired_response.model_dump(mode="json")
    assert aired_payload["is_gray"] is False
    assert aired_payload["is_unaired"] is False
    assert aired_json["start_date"] == "2020-01-01T00:00:00Z"
    assert aired_json["source_updated_at"] == "2027-01-01T00:00:00Z"


def test_gray_reason_flags_distinguish_unaired_and_no_resources():
    # 已开播但 updatedAt 为空：灰色原因是“暂无资源”，不是未开播
    no_resources = Bangumi(
        id=4,
        name="已开播暂无资源",
        keyword="4",
        update_time="WEB",
        status=0,
        data_source="mikan",
        start_date=datetime(2020, 1, 1, 0, 0),
        source_updated_at=None,
        is_gray=True,
    )
    no_resources.seasons = []
    no_resources_payload = BangumiListResponse.model_validate(no_resources).model_dump()
    assert no_resources_payload["is_gray"] is True
    assert no_resources_payload["is_unaired"] is False

    # 尚未开播但已有资源：灰色原因是“未开播”，不是暂无资源
    unaired_with_resources = Bangumi(
        id=5,
        name="未开播已有资源",
        keyword="5",
        update_time="Movie",
        status=0,
        data_source="mikan",
        start_date=datetime(2099, 1, 1, 0, 0),
        source_updated_at=datetime(2027, 1, 1, 0, 0),
        is_gray=False,
    )
    unaired_with_resources.seasons = []
    unaired_payload = BangumiListResponse.model_validate(unaired_with_resources).model_dump()
    assert unaired_payload["is_gray"] is False
    assert unaired_payload["is_unaired"] is True
    assert unaired_payload["update_time"] == "Movie"
