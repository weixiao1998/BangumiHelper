from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Bangumi


class DataSourceError(RuntimeError):
    """外部数据源请求失败（网络/超时/非 2xx/响应格式异常）。"""


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@dataclass
class EpisodeInfo:
    title: str
    episode_number: int
    magnet_url: str | None = None
    torrent_url: str | None = None
    file_size: float | None = None
    subtitle_group: str | None = None
    publish_time: datetime | None = None
    # 搜索接口可用的资源元数据（可选；剧集接口可能不提供）
    resource_id: str | None = None
    hash: str | None = None
    bangumi_id: str | None = None
    bangumi_title: str | None = None
    subtitle_group_id: str | None = None
    size_text: str | None = None


@dataclass
class EpisodeSearchPage:
    """单集资源搜索的一页结果。"""

    items: list[EpisodeInfo]
    total: int = 0
    page: int = 1
    page_size: int = 0
    has_more: bool = False


@dataclass
class EpisodePage:
    """番剧剧集列表的一页结果（供定时追更/低频历史回填复用分页元数据）。"""

    items: list[EpisodeInfo]
    page: int = 1
    page_size: int = 0
    total: int = 0
    has_more: bool = False


@dataclass
class BangumiInfo:
    name: str
    keyword: str
    cover: str | None = None
    update_time: str = "Unknown"
    status: int = 0
    data_source: str = "unknown"
    subtitle_groups: str | None = None
    description: str | None = None
    year: int | None = None
    season: str | None = None
    episodes: list[EpisodeInfo] = None
    # API 返回的完整季度历史（year, season 元组），用于多对多关联的全量幂等入库
    seasons: list[tuple[int, str]] | None = None
    start_date: datetime | None = None
    source_updated_at: datetime | None = None
    # None=旧数据/数据源未提供，True=源站 updatedAt 为空（暂无资源），False=有资源
    is_gray: bool | None = None

    def __post_init__(self):
        if self.episodes is None:
            self.episodes = []
        if self.seasons is None:
            self.seasons = []


@dataclass
class BangumiUpdateSignal:
    """轻量更新信号：只用于判断是否需要重新拉取某番剧的剧集。

    优先使用详情接口的 updatedAt（映射到 ``source_updated_at``），避免为了确认
    “有没有新集”而先把全量剧集列表抓一遍。``None`` 表示该数据源/该条目没有可用
    的更新时间信号。
    """

    updated_at: datetime | None = None


def normalize_season_entries(
    raw, fallback_year: int | None = None, fallback_season: str | None = None
) -> list[tuple[int, str]]:
    """把 API/数据源的 seasons 归一化为去重后的 (year, season) 列表。"""
    entries = raw or []
    if not entries and fallback_year is not None and fallback_season is not None:
        entries = [(fallback_year, fallback_season)]
    pairs: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()
    for entry in entries:
        if isinstance(entry, dict):
            year, season = entry.get("year"), entry.get("season")
        elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
            year, season = entry[0], entry[1]
        else:
            continue
        try:
            year_int = int(year)
        except (TypeError, ValueError):
            continue
        season_name = str(season).strip() if season is not None else ""
        if not season_name:
            continue
        key = (year_int, season_name)
        if key not in seen:
            seen.add(key)
            pairs.append(key)
    return pairs


def normalize_season_pairs(info: BangumiInfo) -> list[tuple[int, str]]:
    """把 BangumiInfo.seasons 归一化；未提供完整 seasons 时回退到单个 year/season。

    兼容 dict/元组输入（兼容旧数据源/旧测试构造方式）。不做任何删除。
    """
    return normalize_season_entries(info.seasons, info.year, info.season)


@dataclass
class SubtitleGroupInfo:
    id: str
    name: str


class BaseDataSource(ABC):
    def __init__(self, cfg):
        self.cfg = cfg
        self.proxy = cfg.proxy

    @abstractmethod
    async def fetch_bangumi_calendar(self, year: int | None = None, season: str | None = None) -> list[BangumiInfo]:
        pass

    @abstractmethod
    async def fetch_single_bangumi(self, bangumi_id: str) -> BangumiInfo | None:
        pass

    @abstractmethod
    async def fetch_episode_of_bangumi(self, bangumi_id: str, max_page: int = 3) -> list[EpisodeInfo]:
        pass

    @abstractmethod
    async def search_by_keyword(self, keyword: str, count: int = 3) -> list[EpisodeInfo]:
        pass

    async def search_episodes(self, keyword: str, page: int = 1, page_size: int = 24) -> EpisodeSearchPage:
        """分页搜索单集资源；未实现分页搜索的数据源回退到第一页 search_by_keyword。"""
        episodes = await self.search_by_keyword(keyword)
        safe_page = max(1, int(page))
        safe_page_size = max(1, int(page_size))
        if safe_page != 1:
            return EpisodeSearchPage(items=[], total=len(episodes), page=safe_page, page_size=safe_page_size, has_more=False)
        return EpisodeSearchPage(
            items=episodes[:safe_page_size],
            total=len(episodes),
            page=1,
            page_size=safe_page_size,
            has_more=len(episodes) > safe_page_size,
        )

    async def ensure_bangumi(
        self, session: AsyncSession, bangumi_id: str, *, data_source: str = ""
    ) -> Bangumi | None:
        """按需把单个数据源番剧写入本地数据库；复用详情 TTL 缓存并合并同 ID 并发上游请求。"""
        # 延迟导入避免 base -> search_service 的模块级循环依赖。
        from app.services.search_service import fetch_bangumi_detail_cached

        # API 调用传入真实 data_source 以复用搜索/封面共享缓存；直接调用时按数据源类隔离。
        cache_namespace = data_source or f"class:{type(self).__name__}"
        info = await fetch_bangumi_detail_cached(self, cache_namespace, str(bangumi_id))
        if info is None:
            return None
        if not info.keyword:
            info.keyword = str(bangumi_id)
        try:
            saved = await upsert_bangumi_infos(session, [info])
            return saved.get(info.keyword)
        except IntegrityError:
            # 并发 ensure 同一番剧时，另一请求可能已先插入并触发唯一约束；
            # 回滚后按 keyword 重查：只有确实命中已有记录才当作并发幂等返回，
            # 重查为空说明不是可归并的并发冲突，记录日志并继续抛出，避免误报 404。
            await session.rollback()
            result = await session.execute(select(Bangumi).where(Bangumi.keyword == info.keyword))
            existing = result.scalar_one_or_none()
            if existing is None:
                logger.exception(
                    f"[Ensure] IntegrityError for bangumi {info.keyword} but no existing row found; re-raising"
                )
                raise
            return existing

    async def fetch_bangumi_update_signal(self, bangumi_id: str) -> BangumiUpdateSignal | None:
        """获取番剧的轻量更新信号（默认复用详情接口，不拉取剧集列表）。

        返回 ``None`` 表示数据源明确查不到该条目（如 404）；网络/超时/非 2xx 仍按
        现有约定抛 ``DataSourceError``，由调用方保留本地数据并等待下轮复查。
        """
        info = await self.fetch_single_bangumi(bangumi_id)
        if info is None:
            return None
        return BangumiUpdateSignal(updated_at=info.source_updated_at)

    async def fetch_and_save_bangumi(
        self, session: AsyncSession, year: int | None = None, season: str | None = None
    ) -> list[BangumiInfo]:
        bangumi_list = await self.fetch_bangumi_calendar(year=year, season=season)
        if not bangumi_list:
            return bangumi_list
        await upsert_bangumi_infos(session, bangumi_list)
        return bangumi_list


async def upsert_bangumi_infos(
    session: AsyncSession,
    bangumi_list: list[BangumiInfo],
) -> dict[str, Bangumi]:
    """批量幂等 upsert 番剧元信息与完整 seasons，不删除旧的季度关联。

    日历刷新与按需 ensure 共用该逻辑：一次预查已有番剧、一次预查季度关联，避免 N+1。
    """
    from app.models.models import Bangumi, BangumiSeason

    if not bangumi_list:
        return {}

    # 批量预查已有番剧，避免逐条 SELECT（N+1）
    keywords = list(dict.fromkeys(info.keyword for info in bangumi_list))
    existing_result = await session.execute(select(Bangumi).where(Bangumi.keyword.in_(keywords)))
    existing_by_keyword = {b.keyword: b for b in existing_result.scalars().all()}

    added_new = False
    for bangumi_info in bangumi_list:
        bangumi = existing_by_keyword.get(bangumi_info.keyword)
        if bangumi is None:
            pending_at = _as_utc(bangumi_info.source_updated_at)
            bangumi = Bangumi(
                name=bangumi_info.name,
                keyword=bangumi_info.keyword,
                cover=bangumi_info.cover,
                update_time=bangumi_info.update_time,
                status=bangumi_info.status,
                data_source=bangumi_info.data_source,
                subtitle_groups=bangumi_info.subtitle_groups,
                description=bangumi_info.description,
                start_date=bangumi_info.start_date,
                source_updated_at=bangumi_info.source_updated_at,
                is_gray=bangumi_info.is_gray,
                # 新番首次带非空 updatedAt 即建立待同步优先任务；updatedAt 为空不标记。
                episode_sync_pending_at=pending_at,
            )
            session.add(bangumi)
            existing_by_keyword[bangumi_info.keyword] = bangumi
            added_new = True
        else:
            # 重新抓取时刷新已有番剧元信息：周几/类别可能已修正（如 OVA/剧场版），标题/封面也可能变化。
            bangumi.update_time = bangumi_info.update_time
            if bangumi_info.name:
                bangumi.name = bangumi_info.name
            if bangumi_info.cover:
                bangumi.cover = bangumi_info.cover
            if bangumi_info.description:
                bangumi.description = bangumi_info.description
            if bangumi_info.subtitle_groups:
                bangumi.subtitle_groups = bangumi_info.subtitle_groups
            # start_date 也显式写回（含 None）：上游清空 startDate 时清除本地旧值，
            # 避免 is_unaired 永久残留。
            bangumi.start_date = bangumi_info.start_date
            # 数据源明确提供灰卡状态或非空 updatedAt 时更新；旧数据源两者都没给时保持本地值。
            if bangumi_info.is_gray is not None or bangumi_info.source_updated_at is not None:
                previous_updated_at = _as_utc(bangumi.source_updated_at)
                incoming_updated_at = _as_utc(bangumi_info.source_updated_at)
                if bangumi_info.is_gray is not None:
                    bangumi.is_gray = bangumi_info.is_gray
                bangumi.source_updated_at = bangumi_info.source_updated_at
                # 日历刷新直接复用本次 API 的 updatedAt：新变化（含首次非空）标记待同步，
                # 清空 updatedAt 则撤销待同步；不变时保留已有标记（可能尚未被剧集任务消费）。
                if incoming_updated_at is None:
                    bangumi.episode_sync_pending_at = None
                elif previous_updated_at != incoming_updated_at:
                    pending_at = _as_utc(bangumi.episode_sync_pending_at)
                    bangumi.episode_sync_pending_at = (
                        max(pending_at, incoming_updated_at) if pending_at is not None else incoming_updated_at
                    )

    if added_new:
        await session.flush()  # 批量取得新番剧的 id

    # 全量记录 API 返回的完整 seasons：按 (bangumi_id, year, season) 一次性预查并幂等补缺，
    # 不删除旧关联（历史数据可能被 API 截断/修正，旧关联仅影响日历筛选与标签）。
    desired_seasons: set[tuple[int, int, str]] = set()
    bangumi_ids: set[int] = set()
    for bangumi_info in bangumi_list:
        bangumi = existing_by_keyword[bangumi_info.keyword]
        bangumi_ids.add(bangumi.id)
        for season_year, season_name in normalize_season_pairs(bangumi_info):
            desired_seasons.add((bangumi.id, season_year, season_name))

    if desired_seasons:
        existing_seasons_result = await session.execute(
            select(BangumiSeason).where(BangumiSeason.bangumi_id.in_(bangumi_ids))
        )
        existing_seasons = {
            (row.bangumi_id, row.year, row.season) for row in existing_seasons_result.scalars().all()
        }
        missing_seasons = sorted(desired_seasons - existing_seasons)
        if missing_seasons:
            session.add_all(
                [
                    BangumiSeason(bangumi_id=bangumi_id, year=season_year, season=season_name)
                    for bangumi_id, season_year, season_name in missing_seasons
                ]
            )

    await session.commit()
    return {keyword: existing_by_keyword[keyword] for keyword in keywords if keyword in existing_by_keyword}
