from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import FilterMode
from app.core.database import Base
from app.core.utils import utc_now


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    rss_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    subscriptions: Mapped[list[Subscription]] = relationship(back_populates="user", cascade="all, delete-orphan")
    filters: Mapped[list[BangumiFilter]] = relationship(back_populates="user", cascade="all, delete-orphan")
    subscription_groups: Mapped[list[SubscriptionGroup]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Bangumi(Base):
    __tablename__ = "bangumi"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    keyword: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    cover: Mapped[str | None] = mapped_column(String(500), nullable=True)
    update_time: Mapped[str] = mapped_column(String(10), default="Unknown")
    # 历史遗留整数状态，当前业务未赋值/未使用；灰卡/未开播状态使用下方显式字段，避免复用本字段
    status: Mapped[int] = mapped_column(Integer, default=0)
    data_source: Mapped[str] = mapped_column(String(50), default="mikan")
    subtitle_groups: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 灰色/未放送状态（migration 015）：均允许为空，兼容迁移前的既有数据。
    # start_date / source_updated_at 存 UTC（source_updated_at 整秒，兼容 MySQL DATETIME(0)）；
    # is_gray=None 表示旧数据/尚未同步，
    # True 表示蜜柑 updatedAt 为空（暂无资源），False 表示有资源。
    start_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_gray: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 剧集定时刷新（自适应退避）状态
    last_episode_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    episode_check_interval: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 秒
    # 日历刷新检测到 updatedAt 新变化时的待同步标记（migration 016）。
    # 存触发变化的上游 updatedAt，既作为持久化待办，也用于“最新变化优先”排序；成功后清空。
    episode_sync_pending_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 长番历史回填游标（migration 016）：4..50 表示下一页要补的页号；None 表示无待办。
    # 达到 50 页上限仍 has_more 时停止并记录 capped_total，避免反复从第 4 页重启。
    episode_backfill_next_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    episode_backfill_capped_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    episodes: Mapped[list[Episode]] = relationship(back_populates="bangumi", cascade="all, delete-orphan")
    subscriptions: Mapped[list[Subscription]] = relationship(back_populates="bangumi", cascade="all, delete-orphan")
    seasons: Mapped[list[BangumiSeason]] = relationship(back_populates="bangumi", cascade="all, delete-orphan")


class Episode(Base):
    __tablename__ = "episodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    bangumi_id: Mapped[int] = mapped_column(Integer, ForeignKey("bangumi.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    episode_number: Mapped[int] = mapped_column(Integer, default=0)
    torrent_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    magnet_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size: Mapped[float | None] = mapped_column(Float, nullable=True)
    subtitle_group: Mapped[str | None] = mapped_column(String(100), nullable=True)
    publish_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    bangumi: Mapped[Bangumi] = relationship(back_populates="episodes")


class BangumiSeason(Base):
    """番剧与播出季度的多对多关联。

    一部番剧可跨多个季度（如半年番关联 2 个季度、年番关联 4 个季度），
    因此用关联表而非在 bangumi 上加 year/season 列。
    season 取值：春/夏/秋/冬（与蜜柑 seasonStr 参数一致）。
    """

    __tablename__ = "bangumi_seasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    bangumi_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("bangumi.id", ondelete="CASCADE"), nullable=False, index=True
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    season: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    __table_args__ = (UniqueConstraint("bangumi_id", "year", "season", name="uq_bangumi_season"),)

    bangumi: Mapped[Bangumi] = relationship(back_populates="seasons")


class Subscription(Base):
    """用户对番剧的订阅：属于一个订阅组，一份过滤规则来源。

    投递方式只有 RSS（服务器出 feed，用户的下载器拉取）：本项目的目标形态是公网共享
    实例，用户下载器位于各自 NAT 之后，服务器无法主动推送，因此不存在"服务器直推
    下载器"的字段与逻辑（详见 documents/auto-download-redesign.md）。
    """

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subscription_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    bangumi_id: Mapped[int] = mapped_column(Integer, ForeignKey("bangumi.id", ondelete="CASCADE"), nullable=False)
    # 1=启用，0=暂停（暂停的订阅不输出到 RSS）
    status: Mapped[int] = mapped_column(Integer, default=1)
    # 过滤规则来源：inherit=用订阅组的默认规则，custom=用订阅自身的规则（互斥，不叠加）
    filter_mode: Mapped[str] = mapped_column(String(10), default=FilterMode.INHERIT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    user: Mapped[User] = relationship(back_populates="subscriptions")
    group: Mapped[SubscriptionGroup] = relationship(back_populates="subscriptions")
    bangumi: Mapped[Bangumi] = relationship(back_populates="subscriptions")
    filter: Mapped[BangumiFilter | None] = relationship(back_populates="subscription", uselist=False, cascade="all, delete-orphan")


class SubscriptionGroup(Base):
    """用户自定义的订阅组：组内多部番剧共享一份默认过滤规则与一条组 RSS。

    - group.status=0 时整组暂停：组 feed 返回 404，用户级全部 feed 跳过该组；
    - 组默认规则是订阅 filter_mode=inherit 时唯一生效的规则，与订阅自定义规则互斥。
    """

    __tablename__ = "subscription_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 1=启用，0=暂停
    status: Mapped[int] = mapped_column(Integer, default=1)
    rss_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    include_keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclude_keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    subtitle_groups: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(String(100), nullable=True)
    regex_pattern: Mapped[str | None] = mapped_column(String(500), nullable=True)
    min_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_subscription_groups_user_name"),)

    user: Mapped[User] = relationship(back_populates="subscription_groups")
    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="group", cascade="all, delete-orphan"
    )


class BangumiFilter(Base):
    __tablename__ = "bangumi_filters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    subscription_id: Mapped[int] = mapped_column(Integer, ForeignKey("subscriptions.id", ondelete="CASCADE"), unique=True, nullable=False)
    bangumi_name: Mapped[str] = mapped_column(String(255), nullable=False)
    include_keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclude_keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    subtitle_groups: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(String(100), nullable=True)
    regex_pattern: Mapped[str | None] = mapped_column(String(500), nullable=True)
    min_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    user: Mapped[User] = relationship(back_populates="filters")
    subscription: Mapped[Subscription] = relationship(back_populates="filter")


class SubtitleGroup(Base):
    __tablename__ = "subtitle_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    data_source: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class InviteCode(Base):
    __tablename__ = "invite_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    created_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    used_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    is_used: Mapped[bool] = mapped_column(Boolean, default=False)
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    current_uses: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    creator: Mapped[User] = relationship(foreign_keys=[created_by])
    user: Mapped[User | None] = relationship(foreign_keys=[used_by])


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
