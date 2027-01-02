import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_maker
from app.core.utils import current_anime_season, normalize_utc_second, utc_now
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

# 当前季且已有 updatedAt 信号的番剧：变化由日历刷新标记为待同步，未变化时只保留 24h 全量兜底，
# 防止上游 updatedAt 异常/缺失导致漏集，同时降低无谓轮询。
_EPISODE_SIGNAL_FALLBACK_INTERVAL = 24 * 60 * 60

# 滑动窗口：每轮最多刷新多少番剧。番剧总量增长时单轮请求量固定，不会无限上升。
# 待同步项优先处理（每轮 ≤10 部）；普通活跃兜底另有 ≤9 部预算，避免大批历史刷新标记饿死常规任务。
# 单轮最坏请求数：10*3 + 9*3 + 10*(1 轻量信号 + 3 页) + 2 页回填 = 99，不超过旧策略 100。
_EPISODE_PENDING_BATCH_SIZE = 10
_EPISODE_REFRESH_BATCH_SIZE = 9
# 最近一集发表时间距今超过该天数即视为停更：不再每个常规 CD 都全量拉剧集，
# 而是改走下方低频轻量复查（不再永久移出候选）。
_EPISODE_STALE_DAYS = 15
# 停更番的低频复查周期：每 24 小时检查一次轻量更新信号（详情 updatedAt）。
_EPISODE_STALE_RECHECK_INTERVAL = 24 * 60 * 60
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


async def refresh_bangumi_calendar():
    logger.info(f"[Scheduler] Starting bangumi calendar refresh at {datetime.now()}")

    # 当前正在播放的季度（北京时间 Asia/Shanghai）：自动刷新当前季并为番剧打上季度标签；
    # 历史季度由管理界面上手动刷新。
    year, season = current_anime_season()

    for source_name in get_available_data_sources():
        if calendar_refresh_lock.locked():
            logger.info(f"[Scheduler] Calendar refresh skipped for {source_name}: another refresh is running")
            continue
        await calendar_refresh_lock.acquire()
        source = None
        try:
            source = await get_data_source(source_name)
            async with async_session_maker() as session:
                bangumi_list = await source.fetch_and_save_bangumi(session, year=year, season=season)
                logger.info(f"[Scheduler] Refreshed {len(bangumi_list)} bangumi from {source_name}")
        except Exception as e:
            logger.error(f"[Scheduler] Failed to refresh {source_name}: {e}")
        finally:
            try:
                if source is not None:
                    try:
                        await source.close()
                    except Exception as close_error:
                        logger.warning(f"[Scheduler] Failed to close source {source_name}: {close_error}")
            finally:
                calendar_refresh_lock.release()

    logger.info(f"[Scheduler] Bangumi calendar refresh completed at {datetime.now()}")


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _as_utc_second(dt: datetime | None) -> datetime | None:
    return normalize_utc_second(dt)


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


def _is_current_anime_season(bangumi: Bangumi, current_year: int, current_season: str) -> bool:
    for season in getattr(bangumi, "seasons", None) or ():
        if getattr(season, "year", None) == current_year and getattr(season, "season", None) == current_season:
            return True
    return False


def _active_refresh_interval(bangumi: Bangumi, current_year: int, current_season: str) -> int:
    """活跃番剧的下一次全量刷新间隔。

    当前季已有 updatedAt 信号时，日历刷新会在变化时直接标记待同步；这里只保留 24h
    低频全量兜底。没有 updatedAt 或非当前季时沿用原自适应 CD（1h–12h）。
    """
    has_current_season_signal = _as_utc_second(bangumi.source_updated_at) is not None and _is_current_anime_season(
        bangumi, current_year, current_season
    )
    if has_current_season_signal:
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
    """定时刷新番剧剧集：日历信号待同步优先 + 自适应/24h 兜底 + 停更复查 + 有界历史回填。

    - 日历刷新检测到 updatedAt 变化时写入 episode_sync_pending_at；本轮优先处理这类番剧
      （按最新变化倒序，每轮最多 _EPISODE_PENDING_BATCH_SIZE 部），成功后清空标记；
    - 当前季且已有 updatedAt 信号的番剧未变化时，仅保留 24h 低频全量兜底；没有信号或
      非当前季的活跃番剧沿用 1h–12h 自适应 CD（每轮另限 _EPISODE_REFRESH_BATCH_SIZE 部）；
    - 最近一集发表时间超过 _EPISODE_STALE_DAYS 天的停更番按 24h 低频复查轻量信号，
      每轮另限 _EPISODE_STALE_RECHECK_BATCH_SIZE 部，只有信号变化/本地无剧集才拉剧集；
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
    checked = 0
    refreshed = 0
    added_total = 0
    pending_refreshed = 0
    stale_rechecked = 0
    stale_unchanged = 0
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
                recent_publish = _as_utc(
                    max((ep.publish_time for ep in bangumi.episodes if ep.publish_time), default=None)
                )
                is_stale = recent_publish is not None and (now - recent_publish).days > _EPISODE_STALE_DAYS
                sort_key = last_check if last_check is not None else datetime(1970, 1, 1, tzinfo=UTC)
                if is_stale:
                    if (
                        last_check is not None
                        and (now - last_check).total_seconds() < _EPISODE_STALE_RECHECK_INTERVAL
                    ):
                        continue
                    checked += 1
                    stale_due.append((sort_key, candidate))
                    continue

                interval = _active_refresh_interval(bangumi, current_year, current_season)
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

        # 5) 停更番：低频轻量复查，只有上游有变化或本地无剧集时才拉剧集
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
                        bangumi.episode_check_interval = _next_episode_interval(
                            _EPISODE_STALE_RECHECK_INTERVAL, added
                        )
                        await session.commit()
                        refreshed += 1
                        added_total += added
                    else:
                        # 上游明确无变化（或 404 无信号）：保留本地剧集，只记录检查结果
                        bangumi.last_episode_check_at = now
                        bangumi.episode_check_interval = _EPISODE_STALE_RECHECK_INTERVAL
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
        f"(capped {backfill_capped})"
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
        refresh_episodes,
        trigger=IntervalTrigger(hours=settings.EPISODE_REFRESH_INTERVAL),
        id="refresh_episodes",
        replace_existing=True,
    )

    scheduler.start()
    logger.info(
        f"[Scheduler] Started, calendar every {settings.CALENDAR_REFRESH_INTERVAL}h, episodes every "
        f"{settings.EPISODE_REFRESH_INTERVAL}h"
    )

    await refresh_bangumi_calendar()


async def stop_scheduler():
    global scheduler

    if scheduler is not None:
        scheduler.shutdown()
        scheduler = None
        logger.info("[Scheduler] Stopped")
