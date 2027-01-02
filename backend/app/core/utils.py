from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BEIJING_TZ = timezone(timedelta(hours=8))
try:
    SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # pragma: no cover - 无 tzdata 的极简环境兜底
    SHANGHAI_TZ = BEIJING_TZ


def utc_now() -> datetime:
    return datetime.now(UTC)


def beijing_to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BEIJING_TZ)
    return dt.astimezone(UTC)


def parse_utc_datetime(value: str | datetime | None) -> datetime | None:
    """解析蜜柑 API 的时间字段为 UTC aware datetime。

    蜜柑 API v1 的 startDate / updatedAt / publishedAt 是 UTC 时间但字符串不带时区偏移，
    因此无偏移字符串必须直接按 UTC 解释；不能再按北京时间做一次 +8/-8 转换。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def normalize_utc_second(value: datetime | None) -> datetime | None:
    """归一化为 UTC aware 且丢弃微秒的整秒时间。

    MySQL 既有 ``DATETIME(0)`` 列（``source_updated_at`` / ``episode_sync_pending_at``）
    存不下微秒；若上游 ``updatedAt`` 带微秒，直接比较会在每次刷新时误判为变化并重复标记
    待同步。因此 updatedAt 链路统一在解析、写入和比较时截断到整秒。
    """
    if value is None:
        return None
    utc_value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return utc_value.replace(microsecond=0)


def current_anime_season(now: datetime | None = None) -> tuple[int, str]:
    """根据北京时间推算正在播放的季度，返回 (year, 春/夏/秋/冬)。

    动画季度按放送起始月划分：
      1-3 月 冬季（冬），4-6 月 春季（春），7-9 月 夏季（夏），10-12 月 秋季（秋）。
    前后端统一以 Asia/Shanghai 的月份/年份为准，避免 UTC 月初与北京时间相差 8 小时
    导致 12 月 31 日 UTC 傍晚被错误判断为上一年秋季。
    ``now`` 省略时取当前 UTC 时间；传入无时区 datetime 时按 UTC 解释。
    """
    now = now or utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    shanghai_now = now.astimezone(SHANGHAI_TZ)
    month = shanghai_now.month
    if month in (1, 2, 3):
        season = "冬"
    elif month in (4, 5, 6):
        season = "春"
    elif month in (7, 8, 9):
        season = "夏"
    else:
        season = "秋"
    return shanghai_now.year, season


_ANIME_SEASON_CHRONOLOGICAL_ORDER = ("冬", "春", "夏", "秋")


def previous_anime_season(year: int, season: str) -> tuple[int, str]:
    """返回指定季度的上一个季度（跨年时年份减 1，例如 2027 冬 -> 2026 秋）。"""
    try:
        index = _ANIME_SEASON_CHRONOLOGICAL_ORDER.index(season)
    except ValueError as exc:
        raise ValueError(f"无效的季度: {season}") from exc
    if index == 0:
        return year - 1, _ANIME_SEASON_CHRONOLOGICAL_ORDER[-1]
    return year, _ANIME_SEASON_CHRONOLOGICAL_ORDER[index - 1]


def recent_old_anime_seasons(now: datetime | None = None, count: int = 4) -> list[tuple[int, str]]:
    """基于 Asia/Shanghai 当前季度返回最近 ``count`` 个旧季度（由近到远）。

    例如当前为 2027 冬时返回：2026 秋、2026 夏、2026 春、2026 冬。
    """
    if count < 0:
        raise ValueError("count 不能为负数")
    year, season = current_anime_season(now)
    result: list[tuple[int, str]] = []
    for _ in range(count):
        year, season = previous_anime_season(year, season)
        result.append((year, season))
    return result
