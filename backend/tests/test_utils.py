from datetime import UTC, datetime, timedelta, timezone

from app.core.utils import (
    beijing_to_utc,
    current_anime_season,
    normalize_utc_second,
    parse_utc_datetime,
    previous_anime_season,
    recent_old_anime_seasons,
)


def test_beijing_to_utc_naive_treated_as_beijing():
    # 无时区的北京时间按 +8 处理；2024-01-01 00:00 北京 = 2023-12-31 16:00 UTC
    utc = beijing_to_utc(datetime(2024, 1, 1, 0, 0, 0))
    assert utc.year == 2023
    assert utc.month == 12
    assert utc.day == 31
    assert utc.hour == 16


def test_beijing_to_utc_aware_passthrough():
    utc = beijing_to_utc(datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC))
    assert utc.hour == 0  # 自带 UTC 时区则直接转


def test_parse_utc_datetime_naive_is_utc_without_double_conversion():
    # 蜜柑 API 的无偏移字符串本身就是 UTC，不能再按北京时间减 8 小时
    utc = parse_utc_datetime("2026-12-21T12:09:00")
    assert utc == datetime(2026, 12, 21, 12, 9, 0, tzinfo=UTC)
    assert utc is not None and utc.utcoffset() == timedelta(0)

    # 带偏移的时间正常转换到 UTC
    converted = parse_utc_datetime("2026-12-21T20:09:00+08:00")
    assert converted == datetime(2026, 12, 21, 12, 9, 0, tzinfo=UTC)
    assert parse_utc_datetime(None) is None


def test_normalize_utc_second_truncates_microseconds_and_normalizes_timezone():
    assert normalize_utc_second(None) is None
    assert normalize_utc_second(datetime(2027, 1, 1, 12, 10, 5, 987654)) == datetime(
        2027, 1, 1, 12, 10, 5, tzinfo=UTC
    )
    assert normalize_utc_second(datetime(2027, 1, 1, 20, 10, 5, 123456, tzinfo=timezone(timedelta(hours=8)))) == datetime(
        2027, 1, 1, 12, 10, 5, tzinfo=UTC
    )


def test_current_anime_season_by_month():
    # 冬：1-3 月
    assert current_anime_season(datetime(2025, 1, 15)) == (2025, "冬")
    assert current_anime_season(datetime(2025, 3, 31)) == (2025, "冬")
    # 春：4-6 月
    assert current_anime_season(datetime(2025, 4, 1)) == (2025, "春")
    assert current_anime_season(datetime(2025, 6, 30)) == (2025, "春")
    # 夏：7-9 月
    assert current_anime_season(datetime(2025, 7, 1)) == (2025, "夏")
    assert current_anime_season(datetime(2025, 9, 30)) == (2025, "夏")
    # 秋：10-12 月
    assert current_anime_season(datetime(2025, 10, 1)) == (2025, "秋")
    assert current_anime_season(datetime(2025, 12, 31)) == (2025, "秋")


def test_current_anime_season_defaults_to_now():
    year, season = current_anime_season()
    assert year > 2000
    assert season in ("春", "夏", "秋", "冬")


def test_current_anime_season_uses_asia_shanghai_not_utc():
    # 2026-12-31 16:30 UTC = 2027-01-01 00:30 北京时间 → 2027 冬（而不是 UTC 的 2026 秋）
    assert current_anime_season(datetime(2026, 12, 31, 16, 30, tzinfo=UTC)) == (2027, "冬")
    # 2027-03-31 16:30 UTC = 2027-04-01 00:30 北京时间 → 春
    assert current_anime_season(datetime(2027, 3, 31, 16, 30, tzinfo=UTC)) == (2027, "春")
    # 同一 UTC 日 15:30 = 北京 23:30，仍是冬季
    assert current_anime_season(datetime(2027, 3, 31, 15, 30, tzinfo=UTC)) == (2027, "冬")
    # 传入无时区 datetime 按 UTC 解释，与工具链存储口径一致
    assert current_anime_season(datetime(2026, 12, 31, 16, 30)) == (2027, "冬")


def test_previous_anime_season_handles_quarter_order_and_year_boundary():
    assert previous_anime_season(2027, "冬") == (2026, "秋")
    assert previous_anime_season(2027, "春") == (2027, "冬")
    assert previous_anime_season(2027, "夏") == (2027, "春")
    assert previous_anime_season(2027, "秋") == (2027, "夏")


def test_recent_old_anime_seasons_cross_year_in_recent_to_old_order():
    # 2027 冬 -> 2026 秋、2026 夏、2026 春、2026 冬
    assert recent_old_anime_seasons(datetime(2027, 1, 2, 12, 0, tzinfo=UTC)) == [
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
        (2026, "冬"),
    ]
    assert recent_old_anime_seasons(datetime(2027, 4, 1, tzinfo=UTC), count=4) == [
        (2027, "冬"),
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
    ]


def test_recent_old_anime_seasons_uses_asia_shanghai_quarter_at_utc_boundary():
    # 2026-12-31 16:30 UTC = 2027-01-01 00:30 上海，当前季已是 2027 冬
    assert recent_old_anime_seasons(datetime(2026, 12, 31, 16, 30, tzinfo=UTC)) == [
        (2026, "秋"),
        (2026, "夏"),
        (2026, "春"),
        (2026, "冬"),
    ]
    # 2027-03-31 15:30 UTC 上海仍是 2027 冬；16:30 UTC 已进入 2027 春
    assert recent_old_anime_seasons(datetime(2027, 3, 31, 15, 30, tzinfo=UTC))[0] == (2026, "秋")
    assert recent_old_anime_seasons(datetime(2027, 3, 31, 16, 30, tzinfo=UTC))[0] == (2027, "冬")
