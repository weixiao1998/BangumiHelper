class RegistrationMode:
    OPEN = "open"
    CLOSED = "closed"
    INVITE_ONLY = "invite_only"

    ALL_MODES = [OPEN, CLOSED, INVITE_ONLY]

    @classmethod
    def is_valid(cls, mode: str) -> bool:
        return mode in cls.ALL_MODES


# 订阅语言选项: value 为存储值(逗号分隔), keywords 用于匹配剧集标题
# 前端 LANGUAGE_OPTIONS 需与此保持一致
LANGUAGE_OPTIONS = [
    {"value": "简体中字", "keywords": ["简体", "简中", "简繁", "简日", "中字", "chs"]},
    {"value": "繁体中字", "keywords": ["繁体", "繁中", "繁日", "cts"]},
    {"value": "生肉", "keywords": ["生肉", "raw", "无字幕", "無字幕"]},
    {"value": "双语字幕", "keywords": ["双语", "简繁", "简日", "繁日", "中日"]},
]

LANGUAGE_KEYWORDS = {item["value"]: item["keywords"] for item in LANGUAGE_OPTIONS}


class FilterMode:
    """订阅过滤规则的来源。

    INHERIT: 整份使用所属订阅组的组默认规则；CUSTOM: 整份使用订阅自身的规则。
    两者互斥、不叠加，也不做字段级混搭。
    """

    INHERIT = "inherit"
    CUSTOM = "custom"

    ALL_MODES = [INHERIT, CUSTOM]

    @classmethod
    def is_valid(cls, mode: str) -> bool:
        return mode in cls.ALL_MODES


class AnimeSeason:
    """动画季度（与蜜柑 API 的 season 参数一致）。"""

    SPRING = "春"
    SUMMER = "夏"
    AUTUMN = "秋"
    WINTER = "冬"

    ALL_SEASONS = (SPRING, SUMMER, AUTUMN, WINTER)

    # 手动按季度刷新时的合理年份范围：避免明显错误参数打到上游 API。
    MIN_YEAR = 1970
    # 允许刷新当前北京时间年份之后的少量未来季度（数据源可能提前录入下一季）。
    MAX_YEAR_AHEAD = 2

    @classmethod
    def is_valid_season(cls, season: str | None) -> bool:
        return season in cls.ALL_SEASONS

    @classmethod
    def is_valid_year(cls, year: int | None) -> bool:
        if not isinstance(year, int) or isinstance(year, bool):
            return False
        from app.core.utils import current_anime_season

        current_year, _ = current_anime_season()
        return cls.MIN_YEAR <= year <= current_year + cls.MAX_YEAR_AHEAD

    @classmethod
    def year_range(cls) -> tuple[int, int]:
        from app.core.utils import current_anime_season

        current_year, _ = current_anime_season()
        return cls.MIN_YEAR, current_year + cls.MAX_YEAR_AHEAD
