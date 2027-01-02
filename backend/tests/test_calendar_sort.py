"""日历接口分组内卡片排序测试（不连数据库/上游）。"""

from datetime import timedelta
from types import SimpleNamespace

from app.api.endpoints import bangumi as bangumi_endpoint
from app.core.utils import utc_now


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    """只实现 get_calendar 需要的 AsyncSession 子集。"""

    def __init__(self, bangumis, subscribed_ids=()):
        self.bangumis = list(bangumis)
        self.subscribed_ids = list(subscribed_ids)
        self.statements: list[str] = []

    async def execute(self, stmt):
        text = str(stmt)
        self.statements.append(text)
        if "FROM subscriptions" in text:
            return _FakeResult(self.subscribed_ids)
        if "FROM bangumi" in text:
            return _FakeResult(self.bangumis)
        raise AssertionError(f"unexpected query: {text}")


def _bangumi(
    bangumi_id: int,
    *,
    update_time: str = "mon",
    is_gray: bool | None = False,
    start_date=None,
    name: str | None = None,
):
    return SimpleNamespace(
        id=bangumi_id,
        name=name or f"番剧 {bangumi_id}",
        keyword=f"kw-{bangumi_id}",
        cover=None,
        update_time=update_time,
        status=0,
        data_source="mikan",
        subtitle_groups=None,
        description=None,
        start_date=start_date,
        source_updated_at=None,
        is_gray=is_gray,
        seasons=[],
    )


async def _fetch_calendar(bangumis, subscribed_ids=()):
    return await bangumi_endpoint.get_calendar(
        data_source="mikan",
        year=None,
        season=None,
        session=_FakeSession(bangumis, subscribed_ids),
        current_user=SimpleNamespace(id=7),
    )


async def test_calendar_sorts_resource_status_within_group_and_keeps_ties_stable():
    now = utc_now()
    past = now - timedelta(days=1)
    future = now + timedelta(days=1)

    # 输入刻意打乱优先级，且同优先级内 id 非升序，验证稳定排序保持原有相对顺序。
    bangumis = [
        _bangumi(70, is_gray=True, start_date=future),  # 未开播 → 最后
        _bangumi(30, is_gray=True, start_date=past),  # 已开播暂无资源 → 其次
        _bangumi(10, is_gray=False, start_date=past),  # 有资源 → 最前
        _bangumi(90, is_gray=None, start_date=None),  # 历史 null 不误灰，按有资源处理
        _bangumi(20, is_gray=True, start_date=None),  # 无 start_date，不算未开播 → 已开播暂无资源
        _bangumi(5, is_gray=False, start_date=None),  # 有资源 → 最前
    ]

    calendar = await _fetch_calendar(bangumis)

    assert [day.weekday for day in calendar] == ["mon"]
    items = calendar[0].bangumi_list
    assert [item.id for item in items] == [10, 90, 5, 30, 20, 70]

    by_id = {item.id: item for item in items}
    assert by_id[90].is_gray is None
    assert by_id[70].is_unaired is True
    assert by_id[30].is_unaired is False
    assert by_id[20].is_unaired is False


async def test_calendar_sorts_each_day_and_type_group_independently():
    now = utc_now()
    past = now - timedelta(days=1)
    future = now + timedelta(days=1)

    bangumis = [
        _bangumi(1, update_time="Mon", is_gray=True, start_date=future),
        _bangumi(2, update_time="mon", is_gray=True, start_date=past),
        _bangumi(3, update_time="MON", is_gray=False, start_date=past),
        _bangumi(4, update_time="tue", is_gray=True, start_date=future),
        _bangumi(5, update_time="tue", is_gray=None, start_date=past),
        _bangumi(6, update_time="movie", is_gray=True, start_date=past),
        _bangumi(7, update_time="movie", is_gray=False, start_date=past),
        _bangumi(8, update_time="web", is_gray=True, start_date=future),
        _bangumi(9, update_time="web", is_gray=True, start_date=past),
    ]

    calendar = await _fetch_calendar(bangumis, subscribed_ids=[3])

    grouped = {day.weekday: [item.id for item in day.bangumi_list] for day in calendar}
    # 大小写不同的同一天归一为同一分组；各分组内部独立排序，不跨组移动、不破坏分组顺序。
    assert [day.weekday for day in calendar] == ["mon", "tue", "movie", "web"]
    assert grouped == {
        "mon": [3, 2, 1],
        "tue": [5, 4],
        "movie": [7, 6],
        "web": [9, 8],
    }
    assert [item.is_subscribed for item in calendar[0].bangumi_list] == [True, False, False]
