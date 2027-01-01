import asyncio
from datetime import UTC, datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_maker
from app.core.utils import current_anime_season, utc_now
from app.models.models import Bangumi, Episode
from app.services.data_sources import get_available_data_sources, get_data_source
from app.services.data_sources.base import BangumiUpdateSignal, EpisodeInfo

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

# 滑动窗口：每轮最多刷新多少「到期」番剧。番剧总量增长时单轮请求量固定，不会无限上升。
_EPISODE_REFRESH_BATCH_SIZE = 20
# 最近一集发表时间距今超过该天数即视为停更：不再每个常规 CD 都全量拉剧集，
# 而是改走下方低频轻量复查（不再永久移出候选）。
_EPISODE_STALE_DAYS = 15
# 停更番的低频复查周期：每 24 小时检查一次轻量更新信号（详情 updatedAt）。
_EPISODE_STALE_RECHECK_INTERVAL = 24 * 60 * 60
# 每轮最多复查多少个停更番。与活跃番剧的批量分开，避免互相饿死或请求量无限上升。
_EPISODE_STALE_RECHECK_BATCH_SIZE = 10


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
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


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

    upstream = _as_utc(signal.updated_at)
    local = _as_utc(bangumi.source_updated_at)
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
    """定时刷新番剧剧集：自适应 CD + 停更低频轻量复查 + 每轮限量滑动刷新。

    - 每个番剧记录 last_episode_check_at / episode_check_interval（自适应 CD）；
    - 距上次检查超过自身 CD 才计入候选；但每轮最多只取
      _EPISODE_REFRESH_BATCH_SIZE 个「最久未刷」的到期番剧（滑动窗口），
      番剧总量增长时单轮请求量固定，不会无限上升；
    - 最近一集发表时间距今超过 _EPISODE_STALE_DAYS 天视为停更：不再永久跳过，
      而是按 _EPISODE_STALE_RECHECK_INTERVAL 低频复查（每轮另限
      _EPISODE_STALE_RECHECK_BATCH_SIZE 个），先请求轻量更新信号；
    - 仅当上游 updatedAt 相对本地发生变化、本地 source_updated_at 晚于上次检查
      （日历刷新已推进）或本地无剧集时，才拉取并幂等写入剧集；
      上游明确无变化则保留本地数据并只更新检查结果；
    - 失败保留现有日志/ROLLBACK 语义，不推进 last_episode_check_at，下轮仍会重试。
    仅入库，不触发下载。
    """
    logger.info(f"[Scheduler] Starting episode refresh at {datetime.now()}")

    sources: dict[str, object] = {}
    now = utc_now()
    checked = 0
    refreshed = 0
    added_total = 0
    stale_rechecked = 0
    stale_unchanged = 0
    try:
        async with async_session_maker() as session:
            result = await session.execute(select(Bangumi).options(selectinload(Bangumi.episodes)))
            bangumi_list = result.scalars().all()
            if max_bangumi is not None:
                bangumi_list = bangumi_list[:max_bangumi]

            # 1) 分类到期候选：活跃番剧走常规 CD，停更番走低频轻量复查
            active_due: list[tuple[datetime, Bangumi]] = []
            stale_due: list[tuple[datetime, Bangumi]] = []
            for bangumi in bangumi_list:
                last_check = _as_utc(bangumi.last_episode_check_at)
                recent_publish = _as_utc(
                    max((ep.publish_time for ep in bangumi.episodes if ep.publish_time), default=None)
                )
                is_stale = (
                    recent_publish is not None and (now - recent_publish).days > _EPISODE_STALE_DAYS
                )
                sort_key = last_check if last_check is not None else datetime(1970, 1, 1, tzinfo=UTC)
                if is_stale:
                    if (
                        last_check is not None
                        and (now - last_check).total_seconds() < _EPISODE_STALE_RECHECK_INTERVAL
                    ):
                        continue
                    checked += 1
                    stale_due.append((sort_key, bangumi))
                    continue

                interval = bangumi.episode_check_interval or _EPISODE_MIN_INTERVAL
                if last_check is not None and (now - last_check).total_seconds() < interval:
                    continue
                checked += 1
                # 从未检查过的排最前（优先建立基线）
                active_due.append((sort_key, bangumi))

            # 2) 滑动窗口：按上次检查时间升序（越久未刷越优先）各取有上限的 BATCH
            active_due.sort(key=lambda x: x[0])
            stale_due.sort(key=lambda x: x[0])
            active_batch = active_due[:_EPISODE_REFRESH_BATCH_SIZE]
            stale_batch = stale_due[:_EPISODE_STALE_RECHECK_BATCH_SIZE]

            # 3) 活跃番剧：正常拉取剧集并幂等入库
            for _, bangumi in active_batch:
                # 已移除的数据源（历史遗留行）不再自动刷新，直接跳过，避免每次报错
                if bangumi.data_source not in get_available_data_sources():
                    continue
                interval = bangumi.episode_check_interval or _EPISODE_MIN_INTERVAL
                try:
                    if bangumi.data_source not in sources:
                        sources[bangumi.data_source] = await get_data_source(bangumi.data_source)
                    source = sources[bangumi.data_source]

                    episode_infos = await source.fetch_episode_of_bangumi(
                        bangumi.keyword, max_page=_EPISODE_REFRESH_MAX_PAGE
                    )
                    added = _upsert_episodes(session, bangumi, episode_infos)

                    # 自适应退避：有新增则缩短 CD，无新增则拉长 CD（受上下限约束）
                    bangumi.last_episode_check_at = now
                    bangumi.episode_check_interval = _next_episode_interval(interval, added)

                    await session.commit()
                    refreshed += 1
                    added_total += added
                    await asyncio.sleep(_EPISODE_REFRESH_SLEEP_SECONDS)
                except Exception as e:
                    logger.error(f"[Scheduler] Failed to refresh episodes for {bangumi.name}: {e}")
                    await session.rollback()

            # 4) 停更番：低频轻量复查，只有上游有变化或本地无剧集时才拉剧集
            for _, bangumi in stale_batch:
                if bangumi.data_source not in get_available_data_sources():
                    continue
                last_check = _as_utc(bangumi.last_episode_check_at)
                try:
                    if bangumi.data_source not in sources:
                        sources[bangumi.data_source] = await get_data_source(bangumi.data_source)
                    source = sources[bangumi.data_source]

                    signal = await source.fetch_bangumi_update_signal(bangumi.keyword)
                    needs_fetch = _signal_indicates_update(bangumi, signal, last_check)
                    if needs_fetch:
                        episode_infos = await source.fetch_episode_of_bangumi(
                            bangumi.keyword, max_page=_EPISODE_REFRESH_MAX_PAGE
                        )
                        added = _upsert_episodes(session, bangumi, episode_infos)
                        if signal is not None:
                            bangumi.source_updated_at = _as_utc(signal.updated_at)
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
                    logger.error(f"[Scheduler] Failed to recheck stale episodes for {bangumi.name}: {e}")
                    await session.rollback()
    finally:
        for source in sources.values():
            try:
                await source.close()
            except Exception as e:
                logger.warning(f"[Scheduler] Failed to close episode refresh source: {e}")

    logger.info(
        f"[Scheduler] Episode refresh completed, checked {checked} bangumi, refreshed {refreshed}, "
        f"added {added_total} episodes, stale rechecked {stale_rechecked} (unchanged {stale_unchanged})"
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
