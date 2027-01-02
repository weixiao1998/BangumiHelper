import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_maker
from app.core.utils import (
    current_anime_season,
    normalize_utc_second,
    previous_anime_season,
    utc_now,
)
from app.models.models import Bangumi, Episode
from app.services.data_sources import get_available_data_sources, get_data_source
from app.services.data_sources.base import BangumiUpdateSignal, EpisodeInfo, EpisodePage

scheduler: AsyncIOScheduler | None = None

# 日历刷新（定时任务 + 管理员手动按季度刷新）共用同一把进程内互斥锁，
# 避免两处并发 upsert bangumi / bangumi_seasons 时发生唯一键竞争。
calendar_refresh_lock = asyncio.Lock()

# 定时刷新剧集时的节流参数：串行抓取、番剧间限速，避免触发数据源限流。
# mikan API v1 的剧集接口每页 100 条，max_page=3 即单番最多刷新 300 条。
_EPISODE_REFRESH_MAX_PAGE = 3
_EPISODE_REFRESH_SLEEP_SECONDS = 2.0

# 每个番剧的剧集刷新采用「自适应退避」：
#   本次刷到新增 → 缩短 CD（更快），下限 1 小时；
#   本次无新增     → 拉长 CD（更省），上限 12 小时。
# 因为有上限，周更番剧在两次更新之间也至少每 12 小时刷一次，下一集更新时不会被漏掉。
_EPISODE_MIN_INTERVAL = 60 * 60          # 1h (秒)
_EPISODE_MAX_INTERVAL = 12 * 60 * 60     # 12h (秒)

# 被最近成功季度刷新覆盖且已有 updatedAt 信号的番剧：变化由批量刷新标记为待同步，
# 未变化时只保留 24h 全量兜底（防止上游 updatedAt 异常/缺失导致漏集），停止逐部详情复查。
_EPISODE_SIGNAL_FALLBACK_INTERVAL = 24 * 60 * 60

# 最近 4 个旧季度每天批量刷新一次；当前季仍由上面的每小时任务刷新。
_OLD_SEASONS_BATCH_SIZE = 4
_OLD_SEASONS_REFRESH_INTERVAL_HOURS = 24
# 只把最近一次真实成功的季度刷新视为有效覆盖。旧季每日刷新，24h 后尚未再成功即过期并退回详情检查。
_CALENDAR_COVERAGE_TTL = 24 * 60 * 60

# 滑动窗口：每轮最多刷新多少番剧。番剧总量增长时单轮请求量固定，不会无限上升。
# 待同步项优先处理（每轮 ≤10 部）；普通活跃兜底另有 ≤9 部预算，避免大批历史刷新标记饿死常规任务。
# 单轮最坏请求数：10*3 + 9*3 + 10*(1 轻量信号 + 3 页) + 2 页回填 = 99，不超过旧策略 100。
_EPISODE_PENDING_BATCH_SIZE = 10
_EPISODE_REFRESH_BATCH_SIZE = 9
# 最近一集发表时间距今超过该天数即视为停更：不再每个常规 CD 都全量拉剧集，
# 而是改走下方低频轻量复查（不再永久移出候选）。
_EPISODE_STALE_DAYS = 15
# 停更复查按停更时长分级（超过阈值才升级到下一档），基于最新本地剧集时间而非上次检查时间。
_EPISODE_STALE_RECHECK_INTERVAL = 24 * 60 * 60
_EPISODE_STALE_MID_INTERVAL = 3 * 24 * 60 * 60
_EPISODE_STALE_OLD_INTERVAL = 7 * 24 * 60 * 60
_EPISODE_STALE_ANCIENT_INTERVAL = 30 * 24 * 60 * 60
_EPISODE_STALE_MID_DAYS = 30
_EPISODE_STALE_OLD_DAYS = 90
_EPISODE_STALE_ANCIENT_DAYS = 365
# 每轮最多复查多少个停更番。与活跃番剧的批量分开，避免互相饿死或请求量无限上升。
_EPISODE_STALE_RECHECK_BATCH_SIZE = 10

# 长番历史回填：正常追更仍只取前 3 页；当第 3 页仍 has_more 且本地历史明显不完整时，
# 建立独立低优先级任务，按持久化页游标从第 4 页低频补到第 50 页（约 5000 条）。
# 每轮最多 2 部 / 2 页（每部每轮 1 页），与正常追更预算分开，严格串行并共用 2s 节流。
_EPISODE_BACKFILL_FIRST_PAGE = _EPISODE_REFRESH_MAX_PAGE + 1
_EPISODE_BACKFILL_MAX_PAGE = 50
_EPISODE_BACKFILL_MAX_ITEMS = _EPISODE_BACKFILL_MAX_PAGE * 100
_EPISODE_BACKFILL_BATCH_SIZE = 2
_EPISODE_BACKFILL_PAGE_BUDGET = 2


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _as_utc_second(dt: datetime | None) -> datetime | None:
    return normalize_utc_second(dt)


@dataclass(frozen=True)
class _SeasonCoverage:
    """某个数据源季度最近一次刷新的覆盖状态（仅进程内使用，重启后保守地退回详情检查）。

    ``refreshed_at`` 只在季度刷新真实成功后写入；失败只记录 ``failed_at``，使此前成功覆盖
    立即失效，避免把失败的刷新误当作新鲜信号。
    """

    refreshed_at: datetime | None = None
    keywords: frozenset[str] = frozenset()
    failed_at: datetime | None = None


# key: (data_source, year, season)。覆盖是“优化提示”：进程重启或缺失时只会退回逐部详情检查，
# 不会丢数据，因此用最小进程内状态，不新增 DB 字段/迁移。
_calendar_refresh_coverage: dict[tuple[str, int, str], _SeasonCoverage] = {}


def clear_calendar_refresh_coverage() -> None:
    """清空进程内季度覆盖记录（供测试与诊断使用）。"""
    _calendar_refresh_coverage.clear()


def record_calendar_refresh_success(
    data_source: str,
    year: int,
    season: str,
    bangumi_list,
    *,
    refreshed_at: datetime | None = None,
) -> None:
    """记录一次真实成功的季度刷新及本次返回的番剧范围。"""
    keywords: set[str] = set()
    for info in bangumi_list or ():
        keyword = getattr(info, "keyword", None)
        if keyword is not None and str(keyword):
            keywords.add(str(keyword))
    timestamp = _as_utc_second(refreshed_at or utc_now())
    _calendar_refresh_coverage[(data_source, year, season)] = _SeasonCoverage(
        refreshed_at=timestamp,
        keywords=frozenset(keywords),
        failed_at=None,
    )


def record_calendar_refresh_failure(
    data_source: str,
    year: int,
    season: str,
    *,
    failed_at: datetime | None = None,
) -> None:
    """记录失败但不更新成功时间；此前覆盖立即失效，后续退回逐部详情检查。"""
    key = (data_source, year, season)
    previous = _calendar_refresh_coverage.get(key)
    _calendar_refresh_coverage[key] = _SeasonCoverage(
        refreshed_at=previous.refreshed_at if previous is not None else None,
        keywords=previous.keywords if previous is not None else frozenset(),
        failed_at=_as_utc_second(failed_at or utc_now()),
    )


def _coverage_is_fresh(entry: _SeasonCoverage | None, now: datetime) -> bool:
    if entry is None or entry.refreshed_at is None:
        return False
    refreshed_at = _as_utc(entry.refreshed_at)
    current = _as_utc(now)
    if refreshed_at is None or current is None:
        return False
    if entry.failed_at is not None:
        failed_at = _as_utc(entry.failed_at)
        if failed_at is not None and failed_at >= refreshed_at:
            return False
    return (current - refreshed_at).total_seconds() < _CALENDAR_COVERAGE_TTL


def _calendar_covered_season_keys(
    bangumi: Bangumi,
    tracked_seasons: set[tuple[int, str]],
    now: datetime,
) -> set[tuple[int, str]]:
    """返回被最近一次成功刷新真实覆盖且命中本次返回范围（keyword）的季度集合。"""
    covered: set[tuple[int, str]] = set()
    for season_row in getattr(bangumi, "seasons", None) or ():
        year = getattr(season_row, "year", None)
        season = getattr(season_row, "season", None)
        key = (year, season)
        if key not in tracked_seasons:
            continue
        entry = _calendar_refresh_coverage.get((bangumi.data_source, year, season))
        if entry is None or not _coverage_is_fresh(entry, now):
            continue
        if str(bangumi.keyword) in entry.keywords:
            covered.add(key)
    return covered


def _is_bangumi_covered_by_calendar_refresh(
    bangumi: Bangumi,
    tracked_seasons: set[tuple[int, str]],
    now: datetime,
) -> bool:
    """番剧是否被最近一次成功的当前季/最近 4 旧季刷新真实覆盖。"""
    return bool(_calendar_covered_season_keys(bangumi, tracked_seasons, now))


def _recent_old_seasons(current_year: int, current_season: str) -> list[tuple[int, str]]:
    year, season = current_year, current_season
    old_seasons: list[tuple[int, str]] = []
    for _ in range(_OLD_SEASONS_BATCH_SIZE):
        year, season = previous_anime_season(year, season)
        old_seasons.append((year, season))
    return old_seasons


async def refresh_bangumi_calendar():
    logger.info(f"[Scheduler] Starting bangumi calendar refresh at {datetime.now()}")

    # 当前正在播放的季度（北京时间 Asia/Shanghai）保持每小时自动刷新。
    year, season = current_anime_season()

    for source_name in get_available_data_sources():
        await _refresh_calendar_season(source_name, year, season)

    logger.info(f"[Scheduler] Bangumi calendar refresh completed at {datetime.now()}")


async def _refresh_calendar_season(source_name: str, year: int, season: str) -> bool:
    """刷新单个季度并记录覆盖状态；自动任务等待锁而不是整轮跳过。

    与管理员手动刷新共用进程内锁：手动接口仍采用“锁被占用立即 409”的非阻塞语义，
    自动任务则排队等待锁释放，避免当前季与旧季批次互相冲突时整轮漏刷。
    """
    await calendar_refresh_lock.acquire()
    source = None
    try:
        source = await get_data_source(source_name)
        async with async_session_maker() as session:
            bangumi_list = await source.fetch_and_save_bangumi(session, year=year, season=season)
        record_calendar_refresh_success(source_name, year, season, bangumi_list)
        logger.info(
            f"[Scheduler] Refreshed {len(bangumi_list)} bangumi from {source_name} for {year} {season}"
        )
        return True
    except Exception as e:
        record_calendar_refresh_failure(source_name, year, season)
        logger.error(f"[Scheduler] Failed to refresh {source_name} for {year} {season}: {e}")
        return False
    finally:
        try:
            if source is not None:
                try:
                    await source.close()
                except Exception as close_error:
                    logger.warning(f"[Scheduler] Failed to close source {source_name}: {close_error}")
        finally:
            calendar_refresh_lock.release()


async def refresh_recent_old_seasons():
    """每日批量刷新最近 4 个旧季度（Asia/Shanghai），复用当前季的 fetch/save 与分页逻辑。"""
    logger.info(f"[Scheduler] Starting recent old seasons refresh at {datetime.now()}")
    current_year, current_season = current_anime_season(utc_now())
    old_seasons = _recent_old_seasons(current_year, current_season)
    for source_name in get_available_data_sources():
        for year, season in old_seasons:
            await _refresh_calendar_season(source_name, year, season)
    logger.info(
        f"[Scheduler] Recent old seasons refresh completed at {datetime.now()} "
        f"({', '.join(f'{year} {season}' for year, season in old_seasons)})"
    )


@dataclass(frozen=True)
class _EpisodeCandidate:
    """从初始查询中复制的普通值，避免 rollback expire 后继续触碰 ORM 对象。"""

    id: int
    name: str
    keyword: str
    data_source: str
    initial_backfill_next_page: int | None


def _next_episode_interval(interval: int, added: int) -> int:
    """自适应退避：有新增缩短 CD，无新增拉长 CD（受上下限约束）。"""
    if added > 0:
        return max(_EPISODE_MIN_INTERVAL, interval // 2)
    return min(_EPISODE_MAX_INTERVAL, interval * 2)


def _upsert_episodes(session, bangumi: Bangumi, episode_infos: list[EpisodeInfo]) -> int:
    """把上游剧集列表幂等写入本地；已有剧集不重复插入，只补全缺失的种子/磁力。"""
    existing = {ep.title: ep for ep in bangumi.episodes}
    added = 0
    for info in episode_infos:
        if info.title in existing:
            ep = existing[info.title]
            if not ep.torrent_url and info.torrent_url:
                ep.torrent_url = info.torrent_url
            if not ep.magnet_url and info.magnet_url:
                ep.magnet_url = info.magnet_url
        else:
            episode = Episode(
                bangumi_id=bangumi.id,
                title=info.title,
                episode_number=info.episode_number,
                torrent_url=info.torrent_url,
                magnet_url=info.magnet_url,
                file_size=info.file_size,
                subtitle_group=info.subtitle_group,
                publish_time=info.publish_time,
            )
            session.add(episode)
            existing[info.title] = episode
            added += 1
    return added


def _latest_episode_publish_time(bangumi: Bangumi) -> datetime | None:
    publish_times = [
        publish_time
        for episode in getattr(bangumi, "episodes", None) or ()
        if (publish_time := _as_utc(getattr(episode, "publish_time", None))) is not None
    ]
    return max(publish_times) if publish_times else None


def _stale_recheck_interval(recent_publish: datetime | None, now: datetime) -> int | None:
    """按最新本地剧集时间距今天数返回停更复查间隔；未超过 15 天返回 ``None``。

    边界按“超过阈值才升级到下一档”：
    - >15 且 <=30 天：24h
    - >30 且 <=90 天：3 天
    - >90 且 <=365 天：7 天
    - >365 天：30 天
    """
    publish = _as_utc(recent_publish)
    current = _as_utc(now)
    if publish is None or current is None:
        return None
    age = current - publish
    if age <= timedelta(days=_EPISODE_STALE_DAYS):
        return None
    if age <= timedelta(days=_EPISODE_STALE_MID_DAYS):
        return _EPISODE_STALE_RECHECK_INTERVAL
    if age <= timedelta(days=_EPISODE_STALE_OLD_DAYS):
        return _EPISODE_STALE_MID_INTERVAL
    if age <= timedelta(days=_EPISODE_STALE_ANCIENT_DAYS):
        return _EPISODE_STALE_OLD_INTERVAL
    return _EPISODE_STALE_ANCIENT_INTERVAL


def _active_refresh_interval(bangumi: Bangumi, *, calendar_covered: bool = False) -> int:
    """活跃番剧的下一次全量刷新间隔。

    被最近成功季度刷新覆盖且已有 ``updatedAt`` 信号时，变化由批量刷新标记待同步；
    这里只保留 24h 低频全量兜底。未覆盖（刷新失败/覆盖过期/无信号）时退回原自适应 CD（1h–12h）。
    """
    if calendar_covered and _as_utc_second(bangumi.source_updated_at) is not None:
        return _EPISODE_SIGNAL_FALLBACK_INTERVAL
    return bangumi.episode_check_interval or _EPISODE_MIN_INTERVAL


async def _fetch_latest_episodes(
    source, bangumi_id: str
) -> tuple[list[EpisodeInfo], EpisodePage | None, int]:
    """抓取前 3 页最新剧集，并在数据源支持时返回第 3 页分页元数据。

    支持 fetch_episode_page 的数据源逐页请求（仍是同一次 1..3 页预算），便于判断是否需要
    建立历史回填；旧数据源/测试替身回退到现有 fetch_episode_of_bangumi(max_page=3)。
    """
    page_fetcher = getattr(source, "fetch_episode_page", None)
    if not callable(page_fetcher):
        episodes = await source.fetch_episode_of_bangumi(bangumi_id, max_page=_EPISODE_REFRESH_MAX_PAGE)
        return episodes, None, 0

    episodes: list[EpisodeInfo] = []
    seen: set[str] = set()
    last_page: EpisodePage | None = None
    reached_page = 0
    for page_number in range(1, _EPISODE_REFRESH_MAX_PAGE + 1):
        page_data = await page_fetcher(bangumi_id, page=page_number)
        last_page = page_data
        reached_page = page_number
        for info in page_data.items:
            key = info.resource_id or info.title
            if key in seen:
                continue
            seen.add(key)
            episodes.append(info)
        if not page_data.has_more or not page_data.items:
            break
    return episodes, last_page, reached_page


def _plan_backfill(
    bangumi_name: str,
    *,
    current_next_page: int | None,
    current_capped_total: int | None,
    episodes_before: int,
    added: int,
    last_page: EpisodePage | None,
    reached_page: int | None = None,
) -> tuple[int | None, int | None, bool]:
    """计算回填状态更新（纯函数，供条件 UPDATE 与普通 ORM 提交共用）。"""
    if last_page is None or current_next_page is not None or current_capped_total is not None:
        return current_next_page, current_capped_total, False
    effective_page = last_page.page if reached_page is None else reached_page
    if effective_page < _EPISODE_REFRESH_MAX_PAGE or not last_page.has_more:
        return current_next_page, current_capped_total, False

    local_count = episodes_before + added
    total = last_page.total if last_page.total > 0 else None
    # 首次入库（原先没有任何本地剧集）或已知上游 total 仍大于本地覆盖数量时，才算明显不完整。
    if episodes_before > 0 and (total is None or total <= local_count):
        return current_next_page, current_capped_total, False

    if total is not None and total > _EPISODE_BACKFILL_MAX_ITEMS:
        logger.warning(
            f"[Scheduler] 番剧 {bangumi_name} 上游剧集总数 {total} 超过回填上限 "
            f"{_EPISODE_BACKFILL_MAX_ITEMS}，将仅补到第 {_EPISODE_BACKFILL_MAX_PAGE} 页后停止"
        )
    else:
        logger.info(
            f"[Scheduler] 番剧 {bangumi_name} 第 {_EPISODE_REFRESH_MAX_PAGE} 页仍有更多剧集，"
            f"已排队历史回填（从第 {_EPISODE_BACKFILL_FIRST_PAGE} 页开始）"
        )
    return _EPISODE_BACKFILL_FIRST_PAGE, current_capped_total, True


def _maybe_schedule_backfill(
    bangumi: Bangumi,
    *,
    episodes_before: int,
    added: int,
    last_page: EpisodePage | None,
    reached_page: int | None = None,
) -> bool:
    """最新同步第 3 页仍 has_more 且本地历史明显不完整时，建立低频回填游标。"""
    next_page, capped_total, scheduled = _plan_backfill(
        bangumi.name,
        current_next_page=bangumi.episode_backfill_next_page,
        current_capped_total=bangumi.episode_backfill_capped_total,
        episodes_before=episodes_before,
        added=added,
        last_page=last_page,
        reached_page=reached_page,
    )
    bangumi.episode_backfill_next_page = next_page
    bangumi.episode_backfill_capped_total = capped_total
    return scheduled


async def _load_bangumi(session, bangumi_id: int) -> Bangumi | None:
    """在独立 session 中按 ID 重新加载番剧及其关联，避免复用 rollback 已 expire 的对象。"""
    result = await session.execute(
        select(Bangumi)
        .options(
            selectinload(Bangumi.episodes),
            selectinload(Bangumi.seasons),
        )
        .where(Bangumi.id == bangumi_id)
    )
    # 兼容测试替身忽略 WHERE 的情况；真实数据库查询只会返回目标行。
    for bangumi in result.scalars().all():
        if bangumi.id == bangumi_id:
            return bangumi
    return None


def _signal_indicates_update(
    bangumi: Bangumi, signal: BangumiUpdateSignal | None, last_check: datetime | None
) -> bool:
    """轻量信号是否表明需要重新拉取剧集。

    仅在本地无剧集、上游 updatedAt 与本地 source_updated_at 不一致、或本地
    source_updated_at 已晚于上次剧集检查时间（例如日历刷新已推进该字段）时返回 True；
    上游明确无变化（含 404 无信号）时返回 False，保留本地数据。
    """
    if not bangumi.episodes:
        return True
    if signal is None:
        return False

    upstream = _as_utc_second(signal.updated_at)
    local = _as_utc_second(bangumi.source_updated_at)
    if upstream is None and local is None:
        return False
    if upstream != local:
        return True
    # 日历刷新会直接写入最新的 updatedAt；若该时间晚于上次剧集检查，
    # 说明上次检查之后上游发生了变化，仍需补拉一次剧集。
    if last_check is not None and local is not None and local > last_check:
        return True
    return False


async def refresh_episodes(max_bangumi: int | None = None):
    """定时刷新番剧剧集：日历信号待同步优先 + 覆盖季度兜底 + 分级停更复查 + 有界历史回填。

    - 日历刷新检测到 updatedAt 变化时写入 episode_sync_pending_at；本轮优先处理这类番剧
      （按最新变化倒序，每轮最多 _EPISODE_PENDING_BATCH_SIZE 部），成功后清空标记；
    - 被最近一次成功刷新覆盖的番剧：以批量刷新 + 待同步为主，停止逐部详情复查。当前季已有
      updatedAt 信号时保留现有 24h 全量兜底；最近 4 旧季由日级批量刷新本身兜底、不逐部拉取；
      始终 updatedAt 为空时跳过例行拉取，等批量刷新出现非空信号进入待同步后再处理；
    - 未被覆盖（刷新失败/覆盖过期/更早历史季）且最近一集超过 _EPISODE_STALE_DAYS 天的
      停更番按停更时长分级（24h / 3d / 7d / 30d）复查轻量信号，每轮另限
      _EPISODE_STALE_RECHECK_BATCH_SIZE 部，只有信号变化/本地无剧集才拉剧集；
    - 最新同步第 3 页仍 has_more 且本地历史明显不完整时，建立独立低频回填游标：每轮
      最多 _EPISODE_BACKFILL_BATCH_SIZE 部 / _EPISODE_BACKFILL_PAGE_BUDGET 页，补到
      第 50 页（约 5000 条）或 has_more=false 停止；total 超上限时持久化记录并告警；
    - 整轮严格串行（并发 1）、每部/每页后 2s 节流；失败回滚且保留待同步标记/回填游标，
      不做 429/5xx/超时退避。仅入库，不触发下载。
    """
    logger.info(f"[Scheduler] Starting episode refresh at {datetime.now()}")

    sources: dict[str, object] = {}
    now = utc_now()
    current_year, current_season = current_anime_season(now)
    tracked_seasons = {
        (current_year, current_season),
        *_recent_old_seasons(current_year, current_season),
    }
    checked = 0
    refreshed = 0
    added_total = 0
    pending_refreshed = 0
    stale_rechecked = 0
    stale_unchanged = 0
    covered_skipped = 0
    backfilled_pages = 0
    backfilled_added = 0
    backfill_capped = 0
    try:
        # 1) 短生命周期只读 session 完成发现与分类；关闭前把候选项复制成普通值。
        # 后续每部番剧使用独立 session 重新加载，任一 rollback 只会 expire 自己的对象。
        async with async_session_maker() as discovery_session:
            result = await discovery_session.execute(
                select(Bangumi).options(
                    selectinload(Bangumi.episodes),
                    selectinload(Bangumi.seasons),
                )
            )
            bangumi_list = result.scalars().all()
            if max_bangumi is not None:
                bangumi_list = bangumi_list[:max_bangumi]

            backfill_candidates: list[_EpisodeCandidate] = []
            pending_due: list[tuple[datetime, _EpisodeCandidate]] = []
            active_due: list[tuple[datetime, _EpisodeCandidate]] = []
            stale_due: list[tuple[datetime, _EpisodeCandidate]] = []
            for bangumi in bangumi_list:
                if bangumi.id is None:
                    continue
                candidate = _EpisodeCandidate(
                    id=bangumi.id,
                    name=bangumi.name,
                    keyword=bangumi.keyword,
                    data_source=bangumi.data_source,
                    initial_backfill_next_page=bangumi.episode_backfill_next_page,
                )
                if bangumi.episode_backfill_next_page is not None:
                    backfill_candidates.append(candidate)

                pending_at = _as_utc_second(bangumi.episode_sync_pending_at)
                if pending_at is not None:
                    checked += 1
                    pending_due.append((pending_at, candidate))
                    continue

                last_check = _as_utc(bangumi.last_episode_check_at)
                recent_publish = _latest_episode_publish_time(bangumi)
                sort_key = last_check if last_check is not None else datetime(1970, 1, 1, tzinfo=UTC)

                season_keys = {
                    (getattr(season_row, "year", None), getattr(season_row, "season", None))
                    for season_row in getattr(bangumi, "seasons", None) or ()
                }
                covered_season_keys = _calendar_covered_season_keys(bangumi, tracked_seasons, now)
                current_season_key = (current_year, current_season)
                has_current_season = current_season_key in season_keys
                if has_current_season:
                    # 当前季以“当前季刷新是否成功覆盖”为准；当前季刷新失败时即使旧季成功也退回兜底。
                    calendar_covered = current_season_key in covered_season_keys
                else:
                    calendar_covered = bool(covered_season_keys)

                if calendar_covered and _as_utc_second(bangumi.source_updated_at) is None:
                    # 已覆盖季度的空 updatedAt 是可信的“暂无资源”：不例行拉 3 页；
                    # 后续批量刷新出现非空 updatedAt 时会写入 pending 再进入待同步队列。
                    covered_skipped += 1
                    continue

                if calendar_covered and not has_current_season:
                    # 旧季已覆盖且有 updatedAt 信号：日级批量刷新本身就是低频兜底，
                    # 之后只等批量刷新变化写入 pending，不再逐部详情或全量拉取。
                    covered_skipped += 1
                    continue

                interval = _active_refresh_interval(bangumi, calendar_covered=calendar_covered)
                if calendar_covered:
                    # 当前季覆盖：批量刷新 + pending 为主，不再逐部请求详情 updatedAt；保留 24h 全量兜底。
                    if last_check is not None and (now - last_check).total_seconds() < interval:
                        continue
                    checked += 1
                    active_due.append((sort_key, candidate))
                    continue

                stale_interval = _stale_recheck_interval(recent_publish, now)
                if stale_interval is not None:
                    if last_check is not None and (now - last_check).total_seconds() < stale_interval:
                        continue
                    checked += 1
                    stale_due.append((sort_key, candidate))
                    continue

                if last_check is not None and (now - last_check).total_seconds() < interval:
                    continue
                checked += 1
                # 从未检查过的排最前（优先建立基线）
                active_due.append((sort_key, candidate))

        # 2) 有界批次：待同步按最新变化倒序；活跃/停更按最久未刷优先。
        # 回填候选只取本轮开始前已存在的游标，避免本轮刚排队的任务在同一轮立即开跑。
        backfill_candidates.sort(
            key=lambda candidate: (
                -(candidate.initial_backfill_next_page or 0),
                candidate.id,
            )
        )
        backfill_batch = backfill_candidates[:_EPISODE_BACKFILL_BATCH_SIZE]
        pending_due.sort(key=lambda item: (item[0], -item[1].id), reverse=True)
        pending_batch = pending_due[:_EPISODE_PENDING_BATCH_SIZE]
        active_due.sort(key=lambda item: item[0])
        stale_due.sort(key=lambda item: item[0])
        active_batch = active_due[:_EPISODE_REFRESH_BATCH_SIZE]
        stale_batch = stale_due[:_EPISODE_STALE_RECHECK_BATCH_SIZE]

        # 3) 待同步项：日历刷新已确认 updatedAt 变化，直接拉前 3 页，不再额外请求详情信号。
        for _, candidate in pending_batch:
            if candidate.data_source not in get_available_data_sources():
                continue
            async with async_session_maker() as session:
                try:
                    bangumi = await _load_bangumi(session, candidate.id)
                    if bangumi is None:
                        continue
                    pending_before = bangumi.episode_sync_pending_at
                    if pending_before is None:
                        # 发现后已被其他执行者消费：不重复抓取，也不覆盖当前状态。
                        continue
                    interval = bangumi.episode_check_interval or _EPISODE_MIN_INTERVAL
                    if candidate.data_source not in sources:
                        sources[candidate.data_source] = await get_data_source(candidate.data_source)
                    source = sources[candidate.data_source]

                    episodes_before = len(bangumi.episodes)
                    episode_infos, last_page, reached_page = await _fetch_latest_episodes(source, bangumi.keyword)
                    added = _upsert_episodes(session, bangumi, episode_infos)
                    next_page, capped_total, _ = _plan_backfill(
                        bangumi.name,
                        current_next_page=bangumi.episode_backfill_next_page,
                        current_capped_total=bangumi.episode_backfill_capped_total,
                        episodes_before=episodes_before,
                        added=added,
                        last_page=last_page,
                        reached_page=reached_page,
                    )

                    # 条件 UPDATE：WHERE pending 仍等于读取时的旧值才清空；若期间日历刷新
                    # 写入了更新的 T2，rowcount=0 保持新标记，只提交本次剧集 upsert。
                    values: dict[str, object] = {
                        "episode_sync_pending_at": None,
                        "last_episode_check_at": now,
                        "episode_check_interval": _next_episode_interval(interval, added),
                        "updated_at": now,
                    }
                    if next_page != bangumi.episode_backfill_next_page:
                        values["episode_backfill_next_page"] = next_page
                    if capped_total != bangumi.episode_backfill_capped_total:
                        values["episode_backfill_capped_total"] = capped_total
                    update_result = await session.execute(
                        update(Bangumi)
                        .where(
                            Bangumi.id == bangumi.id,
                            Bangumi.episode_sync_pending_at == pending_before,
                        )
                        .values(**values)
                        .execution_options(synchronize_session=False)
                    )
                    rowcount = update_result.rowcount or 0
                    await session.commit()
                    refreshed += 1
                    added_total += added
                    if rowcount > 0:
                        pending_refreshed += 1
                    else:
                        logger.info(
                            f"[Scheduler] Pending marker for {candidate.name} changed concurrently; "
                            "kept newer pending state"
                        )
                    await asyncio.sleep(_EPISODE_REFRESH_SLEEP_SECONDS)
                except Exception as e:
                    logger.error(f"[Scheduler] Failed to sync pending episodes for {candidate.name}: {e}")
                    await session.rollback()

        # 4) 活跃番剧兜底：正常拉取前 3 页剧集并幂等入库
        for _, candidate in active_batch:
            # 已移除的数据源（历史遗留行）不再自动刷新，直接跳过，避免每次报错
            if candidate.data_source not in get_available_data_sources():
                continue
            async with async_session_maker() as session:
                try:
                    bangumi = await _load_bangumi(session, candidate.id)
                    if bangumi is None:
                        continue
                    interval = bangumi.episode_check_interval or _EPISODE_MIN_INTERVAL
                    if candidate.data_source not in sources:
                        sources[candidate.data_source] = await get_data_source(candidate.data_source)
                    source = sources[candidate.data_source]

                    episodes_before = len(bangumi.episodes)
                    episode_infos, last_page, reached_page = await _fetch_latest_episodes(source, bangumi.keyword)
                    added = _upsert_episodes(session, bangumi, episode_infos)
                    _maybe_schedule_backfill(
                        bangumi,
                        episodes_before=episodes_before,
                        added=added,
                        last_page=last_page,
                        reached_page=reached_page,
                    )

                    # 自适应退避：有新增则缩短 CD，无新增则拉长 CD（受上下限约束）
                    bangumi.last_episode_check_at = now
                    bangumi.episode_check_interval = _next_episode_interval(interval, added)

                    await session.commit()
                    refreshed += 1
                    added_total += added
                    await asyncio.sleep(_EPISODE_REFRESH_SLEEP_SECONDS)
                except Exception as e:
                    logger.error(f"[Scheduler] Failed to refresh episodes for {candidate.name}: {e}")
                    await session.rollback()

        # 5) 停更番：按停更时长分级做轻量复查，只有上游有变化或本地无剧集时才拉剧集
        for _, candidate in stale_batch:
            if candidate.data_source not in get_available_data_sources():
                continue
            async with async_session_maker() as session:
                try:
                    bangumi = await _load_bangumi(session, candidate.id)
                    if bangumi is None:
                        continue
                    last_check = _as_utc(bangumi.last_episode_check_at)
                    if candidate.data_source not in sources:
                        sources[candidate.data_source] = await get_data_source(candidate.data_source)
                    source = sources[candidate.data_source]
                    stale_interval = (
                        _stale_recheck_interval(_latest_episode_publish_time(bangumi), now)
                        or _EPISODE_STALE_RECHECK_INTERVAL
                    )

                    signal = await source.fetch_bangumi_update_signal(bangumi.keyword)
                    needs_fetch = _signal_indicates_update(bangumi, signal, last_check)
                    if needs_fetch:
                        episodes_before = len(bangumi.episodes)
                        episode_infos, last_page, reached_page = await _fetch_latest_episodes(
                            source, bangumi.keyword
                        )
                        added = _upsert_episodes(session, bangumi, episode_infos)
                        _maybe_schedule_backfill(
                            bangumi,
                            episodes_before=episodes_before,
                            added=added,
                            last_page=last_page,
                            reached_page=reached_page,
                        )
                        if signal is not None:
                            bangumi.source_updated_at = _as_utc_second(signal.updated_at)
                        bangumi.last_episode_check_at = now
                        # 若本次补到了新剧集，下一轮先按最小活跃间隔尽快确认；否则保持停更档位。
                        bangumi.episode_check_interval = (
                            _EPISODE_MIN_INTERVAL if added > 0 else stale_interval
                        )
                        await session.commit()
                        refreshed += 1
                        added_total += added
                    else:
                        # 上游明确无变化（或 404 无信号）：保留本地剧集，只记录检查结果
                        bangumi.last_episode_check_at = now
                        bangumi.episode_check_interval = stale_interval
                        await session.commit()
                        stale_unchanged += 1
                    stale_rechecked += 1
                    await asyncio.sleep(_EPISODE_REFRESH_SLEEP_SECONDS)
                except Exception as e:
                    logger.error(f"[Scheduler] Failed to recheck stale episodes for {candidate.name}: {e}")
                    await session.rollback()

        # 6) 低优先级历史回填：独立预算、严格串行、每轮每部最多推进 1 页
        pages_attempted = 0
        for candidate in backfill_batch:
            if pages_attempted >= _EPISODE_BACKFILL_PAGE_BUDGET:
                break
            if candidate.data_source not in get_available_data_sources():
                continue
            async with async_session_maker() as session:
                try:
                    bangumi = await _load_bangumi(session, candidate.id)
                    if bangumi is None:
                        continue
                    page_number = bangumi.episode_backfill_next_page
                    if page_number is None:
                        continue
                    if page_number < 1 or page_number > _EPISODE_BACKFILL_MAX_PAGE:
                        bangumi.episode_backfill_next_page = None
                        await session.commit()
                        continue

                    if candidate.data_source not in sources:
                        sources[candidate.data_source] = await get_data_source(candidate.data_source)
                    source = sources[candidate.data_source]
                    page_fetcher = getattr(source, "fetch_episode_page", None)
                    if not callable(page_fetcher):
                        logger.warning(
                            f"[Scheduler] Data source {candidate.data_source} has no fetch_episode_page; "
                            f"skip historical backfill for {candidate.name}"
                        )
                        continue

                    pages_attempted += 1
                    page_info = await page_fetcher(bangumi.keyword, page=page_number)
                    added = _upsert_episodes(session, bangumi, page_info.items)
                    page_size = page_info.page_size or 100
                    total = page_info.total
                    capped_changed = False

                    if page_number >= _EPISODE_BACKFILL_MAX_PAGE:
                        bangumi.episode_backfill_next_page = None
                        if page_info.has_more or total > _EPISODE_BACKFILL_MAX_ITEMS:
                            capped_total = (
                                total
                                if total > _EPISODE_BACKFILL_MAX_ITEMS
                                else max(_EPISODE_BACKFILL_MAX_ITEMS, page_number * page_size)
                            )
                            if bangumi.episode_backfill_capped_total is None:
                                bangumi.episode_backfill_capped_total = capped_total
                                capped_changed = True
                            logger.warning(
                                f"[Scheduler] 番剧 {bangumi.name} 历史回填达到 {_EPISODE_BACKFILL_MAX_PAGE} 页上限"
                                f"（约 {_EPISODE_BACKFILL_MAX_ITEMS} 条），上游 total={total}，已停止"
                            )
                        else:
                            logger.info(
                                f"[Scheduler] 番剧 {bangumi.name} 历史回填在第 "
                                f"{_EPISODE_BACKFILL_MAX_PAGE} 页完成"
                            )
                    elif not page_info.has_more or not page_info.items:
                        bangumi.episode_backfill_next_page = None
                        if total > _EPISODE_BACKFILL_MAX_ITEMS:
                            if bangumi.episode_backfill_capped_total is None:
                                bangumi.episode_backfill_capped_total = total
                                capped_changed = True
                            logger.warning(
                                f"[Scheduler] 番剧 {bangumi.name} 上游 total={total} 超过回填上限 "
                                f"{_EPISODE_BACKFILL_MAX_ITEMS}，已在第 {page_number} 页停止"
                            )
                        else:
                            logger.info(
                                f"[Scheduler] 番剧 {bangumi.name} 历史回填在第 {page_number} 页完成"
                            )
                    else:
                        bangumi.episode_backfill_next_page = page_number + 1

                    await session.commit()
                    if capped_changed:
                        backfill_capped += 1
                    backfilled_pages += 1
                    backfilled_added += added
                    await asyncio.sleep(_EPISODE_REFRESH_SLEEP_SECONDS)
                except Exception as e:
                    logger.error(f"[Scheduler] Failed to backfill episodes for {candidate.name}: {e}")
                    await session.rollback()
    finally:
        for source in sources.values():
            try:
                await source.close()
            except Exception as e:
                logger.warning(f"[Scheduler] Failed to close episode refresh source: {e}")

    logger.info(
        f"[Scheduler] Episode refresh completed, checked {checked} bangumi, refreshed {refreshed} "
        f"(pending {pending_refreshed}), added {added_total} episodes, stale rechecked {stale_rechecked} "
        f"(unchanged {stale_unchanged}), backfilled {backfilled_pages} pages/{backfilled_added} episodes "
        f"(capped {backfill_capped}), covered routine skipped {covered_skipped}"
    )


async def start_scheduler():
    global scheduler

    if not settings.SCHEDULER_ENABLED:
        logger.info("[Scheduler] Disabled by configuration")
        return

    if scheduler is not None:
        logger.warning("[Scheduler] Scheduler already running")
        return

    scheduler = AsyncIOScheduler()

    scheduler.add_job(
        refresh_bangumi_calendar,
        trigger=IntervalTrigger(hours=settings.CALENDAR_REFRESH_INTERVAL),
        id="refresh_bangumi_calendar",
        replace_existing=True,
    )

    scheduler.add_job(
        refresh_recent_old_seasons,
        trigger=IntervalTrigger(hours=_OLD_SEASONS_REFRESH_INTERVAL_HOURS),
        id="refresh_recent_old_seasons",
        replace_existing=True,
    )

    scheduler.add_job(
        refresh_episodes,
        trigger=IntervalTrigger(hours=settings.EPISODE_REFRESH_INTERVAL),
        id="refresh_episodes",
        replace_existing=True,
    )

    scheduler.start()
    logger.info(
        f"[Scheduler] Started, calendar every {settings.CALENDAR_REFRESH_INTERVAL}h, recent old seasons every "
        f"{_OLD_SEASONS_REFRESH_INTERVAL_HOURS}h, episodes every {settings.EPISODE_REFRESH_INTERVAL}h"
    )

    # 启动时依次建立当前季与最近 4 旧季的覆盖，后续分别按 1h / 24h 节奏运行。
    await refresh_bangumi_calendar()
    await refresh_recent_old_seasons()


async def stop_scheduler():
    global scheduler

    if scheduler is not None:
        scheduler.shutdown()
        scheduler = None
        logger.info("[Scheduler] Stopped")
