from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, computed_field, field_serializer, field_validator

from app.core.utils import utc_now


def _cover_proxy_url(bangumi_id: int) -> str:
    """返回封面代理地址：由后端下载并缓存封面图片。

    数据库仍保存外部源封面 URL 供缓存下载，响应里统一暴露代理地址，
    避免前端每次从外部源重新加载。
    """
    return f"/api/bangumi/{bangumi_id}/cover"


class UserBase(BaseModel):
    username: str
    email: EmailStr


class UserCreate(UserBase):
    password: str
    invite_code: str | None = None


class UserLogin(BaseModel):
    username: str
    password: str


class UserResponse(UserBase):
    id: int
    is_active: bool
    is_admin: bool
    created_at: datetime

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenPayload(BaseModel):
    sub: int | None = None


class EpisodeBase(BaseModel):
    title: str
    episode_number: int = 0
    torrent_url: str | None = None
    magnet_url: str | None = None
    file_size: float | None = None
    subtitle_group: str | None = None
    publish_time: datetime | None = None


class EpisodeResponse(EpisodeBase):
    id: int
    bangumi_id: int
    created_at: datetime

    class Config:
        from_attributes = True


class EpisodeDetailResponse(EpisodeResponse):
    """RSS 条目落地页所需的剧集信息（免认证）。

    只暴露数据源本来就公开的剧集字段 + 所属番剧名称/封面，不含任何用户数据。
    """

    bangumi_name: str
    bangumi_cover: str | None = None
    data_source: str


def _coerce_seasons(value) -> list[str]:
    """把 bangumi.seasons（SQLAlchemy BangumiSeason 对象列表）转成 "YYYY 季" 标签列表。"""
    if not value:
        return []
    result = []
    for s in value:
        if hasattr(s, "year") and hasattr(s, "season"):
            result.append(f"{s.year} {s.season}")
        elif isinstance(s, str):
            result.append(s)
    return result


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _serialize_utc_datetime(value: datetime | None) -> str | None:
    """把数据库中的 naive UTC 时间序列化为带 Z 标记的 ISO 8601。"""
    utc_value = _as_utc(value)
    if utc_value is None:
        return None
    return utc_value.isoformat().replace("+00:00", "Z")


class BangumiBase(BaseModel):
    name: str
    keyword: str
    cover: str | None = None
    update_time: str = "Unknown"
    status: int = 0
    data_source: str = "mikan"
    subtitle_groups: str | None = None
    description: str | None = None
    # 灰色/未放送状态：is_gray=None 表示迁移前旧数据/尚未同步，不应误判成灰卡；
    # is_unaired 每次按当前 UTC 时间根据 start_date 实时计算。
    start_date: datetime | None = None
    source_updated_at: datetime | None = None
    is_gray: bool | None = None

    @computed_field
    @property
    def is_unaired(self) -> bool:
        start_date = _as_utc(self.start_date)
        return start_date is not None and start_date > utc_now()

    @field_serializer("start_date", "source_updated_at", when_used="json")
    def _serialize_utc_fields(self, value: datetime | None) -> str | None:
        return _serialize_utc_datetime(value)


class BangumiCreate(BangumiBase):
    pass


class BangumiResponse(BangumiBase):
    id: int
    created_at: datetime
    updated_at: datetime
    episodes: list[EpisodeResponse] = []
    seasons: list[str] = []

    @field_validator("seasons", mode="before")
    @classmethod
    def _validate_seasons(cls, v):
        return _coerce_seasons(v)

    @field_serializer("cover")
    def _serialize_cover(self, value: str | None) -> str | None:
        return _cover_proxy_url(self.id) if value else None

    class Config:
        from_attributes = True


class BangumiListResponse(BangumiBase):
    id: int
    is_subscribed: bool = False
    seasons: list[str] = []

    @field_validator("seasons", mode="before")
    @classmethod
    def _validate_seasons(cls, v):
        return _coerce_seasons(v)

    @field_serializer("cover")
    def _serialize_cover(self, value: str | None) -> str | None:
        return _cover_proxy_url(self.id) if value else None

    class Config:
        from_attributes = True


class SubscriptionGroupBrief(BaseModel):
    id: int
    name: str
    status: int

    class Config:
        from_attributes = True


class SubscriptionGroupBase(BaseModel):
    include_keywords: str | None = None
    exclude_keywords: str | None = None
    subtitle_groups: str | None = None
    language: str | None = None
    regex_pattern: str | None = None
    min_episode: int | None = None
    max_episode: int | None = None


class SubscriptionGroupCreate(SubscriptionGroupBase):
    name: str
    description: str | None = None


class SubscriptionGroupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    # 1=启用，0=暂停
    status: int | None = None
    include_keywords: str | None = None
    exclude_keywords: str | None = None
    subtitle_groups: str | None = None
    language: str | None = None
    regex_pattern: str | None = None
    min_episode: int | None = None
    max_episode: int | None = None


class SubscriptionGroupResponse(SubscriptionGroupBase):
    id: int
    user_id: int
    name: str
    description: str | None = None
    status: int
    rss_token: str | None = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class SubscriptionBase(BaseModel):
    bangumi_id: int


class SubscriptionCreate(SubscriptionBase):
    group_id: int
    # 不传时按是否提供了过滤条件推断：有过滤条件=自定义，无=继承组默认规则
    filter_mode: Literal["inherit", "custom"] | None = None
    include_keywords: str | None = None
    exclude_keywords: str | None = None
    subtitle_groups: str | None = None
    language: str | None = None
    regex_pattern: str | None = None
    min_episode: int | None = None
    max_episode: int | None = None


class SubscriptionUpdate(BaseModel):
    # 1=启用，0=暂停（暂停的订阅不输出到 RSS）
    status: int | None = None
    # 移动到其他订阅组
    group_id: int | None = None
    # 过滤规则来源：inherit=组默认规则，custom=订阅自身规则（互斥，不叠加）
    filter_mode: Literal["inherit", "custom"] | None = None


class SubscriptionResponse(SubscriptionBase):
    id: int
    user_id: int
    group_id: int
    status: int
    filter_mode: str
    created_at: datetime
    updated_at: datetime
    group: SubscriptionGroupBrief
    bangumi: BangumiResponse
    filter: BangumiFilterResponse | None = None

    class Config:
        from_attributes = True


class SubscriptionFilteringResponse(BaseModel):
    """某订阅当前生效的过滤情况，供详情页直接渲染（避免前端重复实现过滤逻辑）。"""

    filter_mode: str
    # group / custom / none
    active_source: str
    # 所属订阅组是否已设置默认规则（前端用于解释「继承」的实际效果）
    group_filter_available: bool = False
    # 生效规则允许的字幕组（原始逗号分隔串），用于侧栏「已订阅」标记
    active_subtitle_groups: str | None = None
    matched_episode_ids: list[int] = []


class SubscriptionEpisodeItem(BaseModel):
    """订阅工作区里的本地剧集条目（只读，不触发上游抓取）。"""

    id: int
    title: str
    subtitle_group: str | None = None
    file_size: float | None = None
    published_at: datetime | None = None
    magnet_url: str | None = None
    torrent_url: str | None = None
    matches_rules: bool = True

    @field_serializer("published_at", when_used="json")
    def _serialize_published_at(self, value: datetime | None) -> str | None:
        return _serialize_utc_datetime(value)


class SubscriptionSubtitleGroupFacet(BaseModel):
    """字幕组分面：同时给出本地总数与当前生效规则命中数。"""

    subtitle_group: str
    total_count: int = 0
    matched_count: int = 0


class SubscriptionEpisodesResponse(BaseModel):
    items: list[SubscriptionEpisodeItem] = []
    total: int = 0
    page: int = 1
    page_size: int = 10
    has_more: bool = False
    matched_total: int = 0
    all_total: int = 0
    subtitle_groups: list[SubscriptionSubtitleGroupFacet] = []


class BangumiFilterBase(BaseModel):
    include_keywords: str | None = None
    exclude_keywords: str | None = None
    subtitle_groups: str | None = None
    language: str | None = None
    regex_pattern: str | None = None
    min_episode: int | None = None
    max_episode: int | None = None


class BangumiFilterCreate(BangumiFilterBase):
    pass


class BangumiFilterUpdate(BaseModel):
    include_keywords: str | None = None
    exclude_keywords: str | None = None
    subtitle_groups: str | None = None
    language: str | None = None
    regex_pattern: str | None = None
    min_episode: int | None = None
    max_episode: int | None = None


class BangumiFilterResponse(BangumiFilterBase):
    id: int
    user_id: int
    subscription_id: int
    bangumi_name: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CalendarResponse(BaseModel):
    weekday: str
    bangumi_list: list[BangumiListResponse]


class SearchResult(BaseModel):
    title: str
    episode_number: int
    torrent_url: str | None = None
    magnet_url: str | None = None
    subtitle_group: str | None = None
    publish_time: datetime | None = None
    file_size: float | None = None


class EpisodeSearchItem(BaseModel):
    """单集资源搜索结果条目（保留蜜柑原始匹配信息）。"""

    id: str
    title: str
    episode_number: int = 0
    bangumi_id: str | None = None
    bangumi_title: str | None = None
    subtitle_group: str | None = None
    subtitle_group_id: str | None = None
    size: str | None = None
    file_size: float | None = None
    published_at: datetime | None = None
    magnet_url: str | None = None
    torrent_url: str | None = None
    hash: str | None = None


class EpisodeSearchResponse(BaseModel):
    mode: Literal["episode"] = "episode"
    items: list[EpisodeSearchItem]
    total: int = 0
    page: int = 1
    page_size: int = 0
    has_more: bool = False
    warning: str | None = None


class BangumiSearchItem(BaseModel):
    """番剧模式搜索结果卡片。"""

    bangumi_id: str
    local_id: int | None = None
    name: str
    cover: str | None = None
    # 归一化内容类型：TV / Movie / OVA / WEB（未知时为 None）
    type: str | None = None
    update_time: str = "Unknown"
    seasons: list[str] = []
    is_subscribed: bool = False
    in_library: bool = False
    matched_episode_count: int = 0
    latest_match_at: datetime | None = None
    start_date: datetime | None = None
    source_updated_at: datetime | None = None
    is_gray: bool | None = None
    subtitle_groups: str | None = None

    @computed_field
    @property
    def is_unaired(self) -> bool:
        start_date = _as_utc(self.start_date)
        return start_date is not None and start_date > utc_now()

    @field_serializer("start_date", "source_updated_at", when_used="json")
    def _serialize_utc_fields(self, value: datetime | None) -> str | None:
        return _serialize_utc_datetime(value)


class BangumiSearchResponse(BaseModel):
    mode: Literal["bangumi"] = "bangumi"
    items: list[BangumiSearchItem]
    total: int = 0
    page: int = 1
    page_size: int = 24
    has_more: bool = False
    truncated: bool = False
    # 上游单集还有更多页未聚合（仅聚合前 200 条），用于显式暴露完整性而不是静默丢失。
    upstream_more_unaggregated: bool = False
    warning: str | None = None


class BangumiEnsureRequest(BaseModel):
    bangumi_id: str | int
    data_source: str = "mikan"


class RSSFeedResponse(BaseModel):
    title: str
    link: str
    description: str
    items: list[SearchResult]


class UserRssTokenResponse(BaseModel):
    rss_token: str | None = None


class MessageResponse(BaseModel):
    message: str
    success: bool = True


class BangumiRefreshResponse(MessageResponse):
    """管理员手动刷新番剧列表的结果（按季度刷新时返回该季度入库数量）。"""

    count: int = 0
    year: int | None = None
    season: str | None = None


class InviteCodeCreate(BaseModel):
    max_uses: int = 1
    expires_days: int | None = None


class InviteCodeResponse(BaseModel):
    id: int
    code: str
    created_by: int
    is_used: bool
    max_uses: int
    current_uses: int
    expires_at: datetime | None
    created_at: datetime
    used_at: datetime | None

    class Config:
        from_attributes = True


class RegistrationConfigResponse(BaseModel):
    mode: str
    message: str


# 运行时系统配置（内部使用，含全部字段与默认值）
class SystemSettings(BaseModel):
    mikan_url: str = "https://mikanani.me"
    proxy: str = ""
    registration_mode: str = "open"


# 管理员查询返回（仅暴露仍支持的运行时配置）
class SystemSettingsResponse(BaseModel):
    mikan_url: str
    proxy: str
    registration_mode: str


# 管理员更新（全部可选）
class SystemSettingsUpdate(BaseModel):
    mikan_url: str | None = None
    proxy: str | None = None
    registration_mode: str | None = None
