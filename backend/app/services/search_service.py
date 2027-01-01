"""搜索服务：单集资源字段映射、番剧聚合去重、排序与未入库详情补齐。

约定：
    - 搜索本身不写入数据库；未入库番剧由前端点击时调用 ensure 接口再入库。
    - 番剧模式先聚合上游单集资源（按 bangumiId），再合并本地按标题匹配的番剧，
      统一按 bangumiId 去重。
    - 上游未入库番剧的详情补齐有数量上限、短 TTL 缓存与并发上限，单项失败只降级不整页失败。
"""

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

from loguru import logger

from app.models.models import Bangumi
from app.schemas.schemas import BangumiSearchItem, EpisodeSearchItem
from app.services.data_sources.base import (
    BangumiInfo,
    BaseDataSource,
    DataSourceError,
    EpisodeInfo,
    EpisodeSearchPage,
    normalize_season_pairs,
)

BANGUMI_SEARCH_LIMIT = 24
BANGUMI_SEARCH_MAX_PAGES = 2
BANGUMI_SEARCH_UPSTREAM_PAGE_SIZE = 100
UPSTREAM_DETAIL_FILL_LIMIT = 12
UPSTREAM_DETAIL_CONCURRENCY = 4
DETAIL_CACHE_TTL_SECONDS = 300
DETAIL_CACHE_MAX_SIZE = 256
DETAIL_NEGATIVE_CACHE_TTL_SECONDS = 60
DETAIL_FILL_ITEM_TIMEOUT_SECONDS = 5.0
DETAIL_FILL_OVERALL_TIMEOUT_SECONDS = 7.0
SEARCH_CACHE_TTL_SECONDS = 60
SEARCH_CACHE_MAX_SIZE = 128
SEARCH_UPSTREAM_CONCURRENCY = 8
SEARCH_UPSTREAM_TIMEOUT_SECONDS = 10.0

_WEEKDAY_UPDATE_KEYS = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"}
_DETAIL_NOT_FOUND = object()


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _content_type_from_update_time(update_time: str | None) -> str | None:
    value = (update_time or "").strip()
    if value in {"Movie", "OVA", "WEB"}:
        return value
    if value in _WEEKDAY_UPDATE_KEYS:
        return "TV"
    return None


class TTLCache:
    """带容量上限的短 TTL 缓存，用于详情补齐、搜索页与负缓存。"""

    def __init__(self, ttl: float, max_size: int, clock=time.monotonic):
        self.ttl = ttl
        self.max_size = max(1, max_size)
        self._clock = clock
        self._items: OrderedDict[tuple, tuple[float, object]] = OrderedDict()

    def get(self, key: tuple):
        entry = self._items.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return value

    def set(self, key: tuple, value, ttl: float | None = None) -> None:
        now = self._clock()
        expired = [item_key for item_key, (expires_at, _) in self._items.items() if expires_at <= now]
        for item_key in expired:
            self._items.pop(item_key, None)
        effective_ttl = self.ttl if ttl is None else ttl
        self._items[key] = (now + effective_ttl, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


_detail_cache = TTLCache(ttl=DETAIL_CACHE_TTL_SECONDS, max_size=DETAIL_CACHE_MAX_SIZE)
_search_cache = TTLCache(ttl=SEARCH_CACHE_TTL_SECONDS, max_size=SEARCH_CACHE_MAX_SIZE)


def get_detail_cache() -> TTLCache:
    return _detail_cache


def clear_detail_cache() -> None:
    _detail_cache.clear()


def get_search_cache() -> TTLCache:
    return _search_cache


def clear_search_cache() -> None:
    _search_cache.clear()


class _LoopBoundSemaphore:
    """进程级并发上限；按当前事件循环惰性重建，避免测试中多个事件循环互相绑定。"""

    def __init__(self, limit: int):
        self._limit = max(1, limit)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None

    def _current(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._loop is not loop:
            self._semaphore = asyncio.Semaphore(self._limit)
            self._loop = loop
        return self._semaphore

    async def __aenter__(self):
        await self._current().acquire()
        return self

    async def __aexit__(self, *args):
        self._current().release()
        return False


def _consume_future_exception(future: asyncio.Future) -> None:
    """标记异常已读取，避免无等待者时事件循环打印未取回异常警告。"""
    if not future.cancelled():
        future.exception()


class _LoopBoundInFlight:
    """同 key 并发请求合并（singleflight）；共享结果/异常，完成后移除。"""

    def __init__(self):
        self._loop: asyncio.AbstractEventLoop | None = None
        self._futures: dict[tuple, asyncio.Future] = {}

    async def run(self, key: tuple, factory):
        loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not loop:
            self._futures = {}
        self._loop = loop
        existing = self._futures.get(key)
        if existing is not None:
            return await asyncio.shield(existing)

        future = loop.create_future()
        future.add_done_callback(_consume_future_exception)
        self._futures[key] = future
        try:
            result = await factory()
        except BaseException as exc:
            if not future.done():
                if isinstance(exc, asyncio.CancelledError):
                    # 不让单个调用方的取消把其他等待者一起取消（否则会漏成 BaseException）。
                    future.set_exception(DataSourceError("上游请求已取消"))
                else:
                    future.set_exception(exc)
            raise
        else:
            if not future.done():
                future.set_result(result)
            return result
        finally:
            if self._futures.get(key) is future:
                self._futures.pop(key, None)


# 所有未命中缓存的番剧详情上游请求共用一个进程级并发闸门（含搜索补齐与封面代理）。
_detail_upstream_gate = _LoopBoundSemaphore(UPSTREAM_DETAIL_CONCURRENCY)
_search_upstream_gate = _LoopBoundSemaphore(SEARCH_UPSTREAM_CONCURRENCY)
_detail_inflight = _LoopBoundInFlight()
_search_inflight = _LoopBoundInFlight()


def get_bangumi_detail_from_cache(
    data_source: str,
    bangumi_id: str,
    *,
    cache: TTLCache | None = None,
) -> tuple[bool, BangumiInfo | None]:
    """只读详情缓存（含 404 负缓存），不触发上游请求；返回 (hit, info)。"""
    cache = cache or _detail_cache
    cached = cache.get((data_source, bangumi_id))
    if cached is None:
        return False, None
    if cached is _DETAIL_NOT_FOUND:
        return True, None
    if isinstance(cached, BangumiInfo):
        return True, cached
    return False, None


async def fetch_bangumi_detail_cached(
    source: BaseDataSource,
    data_source: str,
    bangumi_id: str,
    *,
    cache: TTLCache | None = None,
) -> BangumiInfo | None:
    """带短 TTL 缓存（含 404 负缓存）的单个番剧详情查询。"""
    cache = cache or _detail_cache
    key = (data_source, bangumi_id)
    cached = cache.get(key)
    if isinstance(cached, BangumiInfo):
        return cached
    if cached is _DETAIL_NOT_FOUND:
        return None

    async def _fetch() -> BangumiInfo | None:
        # 缓存未命中才占用上游并发闸门；等锁期间若已有并发请求写入缓存则直接复用。
        async with _detail_upstream_gate:
            cached_now = cache.get(key)
            if isinstance(cached_now, BangumiInfo):
                return cached_now
            if cached_now is _DETAIL_NOT_FOUND:
                return None

            info = await source.fetch_single_bangumi(bangumi_id)
            if info is None:
                cache.set(key, _DETAIL_NOT_FOUND, ttl=DETAIL_NEGATIVE_CACHE_TTL_SECONDS)
            else:
                cache.set(key, info)
            return info

    # 同 key（含同一缓存实例）并发未命中合并为一次上游请求。
    return await _detail_inflight.run(("detail", id(cache), data_source, bangumi_id), _fetch)


async def search_episodes_cached(
    source: BaseDataSource,
    data_source: str,
    keyword: str,
    page: int = 1,
    page_size: int = 24,
    *,
    cache: TTLCache | None = None,
    timeout: float | None = None,
) -> EpisodeSearchPage:
    """搜索单集页的短 TTL 缓存 + 同 key singleflight + 上游并发/超时限制。"""
    cache = cache or _search_cache
    safe_page = max(1, int(page))
    safe_page_size = max(1, int(page_size))
    key = (data_source, keyword, safe_page, safe_page_size)
    cached = cache.get(key)
    if isinstance(cached, EpisodeSearchPage):
        return cached

    effective_timeout = SEARCH_UPSTREAM_TIMEOUT_SECONDS if timeout is None else timeout

    async def _fetch() -> EpisodeSearchPage:
        async with _search_upstream_gate:
            cached_now = cache.get(key)
            if isinstance(cached_now, EpisodeSearchPage):
                return cached_now
            try:
                async with asyncio.timeout(max(0.001, effective_timeout)):
                    page_data = await source.search_episodes(
                        keyword,
                        page=safe_page,
                        page_size=safe_page_size,
                    )
            except TimeoutError as exc:
                raise DataSourceError(f"蜜柑搜索请求超时（>{effective_timeout:g}s）") from exc
            cache.set(key, page_data)
            return page_data

    return await _search_inflight.run(("search", id(cache), *key), _fetch)


def episode_resource_key(episode: EpisodeInfo) -> str:
    """稳定的资源标识：优先 Mikan hash，其次 id，再次磁力/种子链接与标题时间。"""
    if episode.resource_id:
        return episode.resource_id
    if episode.hash:
        return episode.hash
    if episode.magnet_url:
        return f"magnet:{episode.magnet_url}"
    if episode.torrent_url:
        return f"torrent:{episode.torrent_url}"
    published = episode.publish_time.isoformat() if episode.publish_time else ""
    return f"{episode.bangumi_id or ''}|{episode.title}|{published}"


def dedupe_episodes(episodes: list[EpisodeInfo]) -> list[EpisodeInfo]:
    """按稳定资源 id/hash 去重，保留首次出现的顺序。"""
    seen: set[str] = set()
    result: list[EpisodeInfo] = []
    for episode in episodes:
        key = episode_resource_key(episode)
        if key in seen:
            continue
        seen.add(key)
        result.append(episode)
    return result


def episode_info_to_item(episode: EpisodeInfo) -> EpisodeSearchItem:
    """把数据源 EpisodeInfo 映射为 API 响应条目。"""
    return EpisodeSearchItem(
        id=episode_resource_key(episode),
        title=episode.title,
        episode_number=episode.episode_number,
        bangumi_id=episode.bangumi_id,
        bangumi_title=episode.bangumi_title,
        subtitle_group=episode.subtitle_group,
        subtitle_group_id=episode.subtitle_group_id,
        size=episode.size_text,
        file_size=episode.file_size,
        published_at=episode.publish_time,
        magnet_url=episode.magnet_url,
        torrent_url=episode.torrent_url,
        hash=episode.hash,
    )


@dataclass(frozen=True)
class UpstreamBangumiMatch:
    """上游单集资源按 bangumiId 聚合后的匹配摘要。"""

    bangumi_id: str
    title: str
    matched_episode_count: int
    latest_match_at: datetime | None


def aggregate_bangumi_matches(episodes: list[EpisodeInfo]) -> dict[str, UpstreamBangumiMatch]:
    """按 bangumiId 聚合去重后的单集资源，统计匹配数与最近匹配时间。"""
    grouped: dict[str, dict] = {}
    for episode in dedupe_episodes(episodes):
        bangumi_id = (episode.bangumi_id or "").strip()
        # 蜜柑搜索里存在 bangumiId=0 / bangumiTitle=null 的未关联资源，
        # 不是可展示的番剧实体，不进入番剧模式聚合。
        if not bangumi_id or bangumi_id.strip("0") == "":
            continue
        title = (episode.bangumi_title or "").strip()
        published = _as_utc(episode.publish_time)
        entry = grouped.get(bangumi_id)
        if entry is None:
            grouped[bangumi_id] = {
                "title": title,
                "count": 1,
                "latest": published,
            }
            continue
        if title and not entry["title"]:
            entry["title"] = title
        entry["count"] += 1
        if published is not None and (entry["latest"] is None or published > entry["latest"]):
            entry["latest"] = published

    return {
        bangumi_id: UpstreamBangumiMatch(
            bangumi_id=bangumi_id,
            title=entry["title"],
            matched_episode_count=entry["count"],
            latest_match_at=entry["latest"],
        )
        for bangumi_id, entry in grouped.items()
    }


def _local_seasons(local: Bangumi) -> list[str]:
    seasons = getattr(local, "seasons", None) or []
    result: list[str] = []
    for season in seasons:
        if hasattr(season, "year") and hasattr(season, "season"):
            result.append(f"{season.year} {season.season}")
    return result


def _info_seasons(info: BangumiInfo) -> list[str]:
    return [f"{year} {season}" for year, season in normalize_season_pairs(info)]


def _local_item(
    local: Bangumi,
    match: UpstreamBangumiMatch | None,
    subscribed_ids: set[int],
) -> BangumiSearchItem:
    cover = f"/api/bangumi/{local.id}/cover" if local.cover else None
    return BangumiSearchItem(
        bangumi_id=str(local.keyword),
        local_id=local.id,
        name=local.name,
        cover=cover,
        type=_content_type_from_update_time(local.update_time),
        update_time=local.update_time or "Unknown",
        seasons=_local_seasons(local),
        is_subscribed=local.id in subscribed_ids,
        in_library=True,
        matched_episode_count=match.matched_episode_count if match else 0,
        latest_match_at=match.latest_match_at if match else None,
        start_date=local.start_date,
        source_updated_at=local.source_updated_at,
        is_gray=local.is_gray,
        subtitle_groups=local.subtitle_groups,
    )


def _source_cover_proxy_url(data_source: str, bangumi_id: str) -> str:
    """未入库番剧的封面统一走自家后端代理/缩略图，避免上游域名/重定向路径问题。"""
    encoded_id = quote(str(bangumi_id), safe="")
    encoded_source = quote(data_source, safe="")
    return f"/api/bangumi/source-cover/{encoded_id}?data_source={encoded_source}"


def _upstream_item(
    bangumi_id: str,
    match: UpstreamBangumiMatch,
    detail: BangumiInfo | None,
    data_source: str,
) -> BangumiSearchItem:
    if detail is not None:
        return BangumiSearchItem(
            bangumi_id=bangumi_id,
            local_id=None,
            name=detail.name or match.title or bangumi_id,
            cover=_source_cover_proxy_url(data_source, bangumi_id) if detail.cover else None,
            type=_content_type_from_update_time(detail.update_time),
            update_time=detail.update_time or "Unknown",
            seasons=_info_seasons(detail),
            is_subscribed=False,
            in_library=False,
            matched_episode_count=match.matched_episode_count,
            latest_match_at=match.latest_match_at,
            start_date=detail.start_date,
            source_updated_at=detail.source_updated_at,
            is_gray=detail.is_gray,
            subtitle_groups=detail.subtitle_groups,
        )

    # 补齐被限额跳过或失败：降级展示标题与匹配资源信息，不影响整页。
    return BangumiSearchItem(
        bangumi_id=bangumi_id,
        local_id=None,
        name=match.title or bangumi_id,
        cover=None,
        type=None,
        update_time="Unknown",
        seasons=[],
        is_subscribed=False,
        in_library=False,
        matched_episode_count=match.matched_episode_count,
        latest_match_at=match.latest_match_at,
        start_date=None,
        source_updated_at=None,
        is_gray=None,
        subtitle_groups=None,
    )


def build_bangumi_search_candidates(
    keyword: str,
    upstream_matches: dict[str, UpstreamBangumiMatch],
    local_bangumis: list[Bangumi],
    subscribed_ids: set[int],
    detail_infos: dict[str, BangumiInfo] | None = None,
    data_source: str = "mikan",
) -> list[BangumiSearchItem]:
    """合并上游聚合结果与本地标题匹配番剧，按 bangumiId 去重并排序。"""
    detail_infos = detail_infos or {}
    local_by_keyword = {str(local.keyword): local for local in local_bangumis}
    items_by_id: dict[str, BangumiSearchItem] = {}

    for bangumi_id, match in upstream_matches.items():
        local = local_by_keyword.get(bangumi_id)
        if local is not None:
            items_by_id[bangumi_id] = _local_item(local, match, subscribed_ids)
        else:
            items_by_id[bangumi_id] = _upstream_item(
                bangumi_id,
                match,
                detail_infos.get(bangumi_id),
                data_source,
            )

    for local in local_bangumis:
        bangumi_id = str(local.keyword)
        if bangumi_id in items_by_id:
            continue
        items_by_id[bangumi_id] = _local_item(local, None, subscribed_ids)

    keyword_norm = keyword.strip().lower()

    def relevance_of(name: str) -> int:
        normalized = (name or "").strip().lower()
        if normalized == keyword_norm:
            return 3
        if normalized.startswith(keyword_norm):
            return 2
        if keyword_norm in normalized:
            return 1
        return 0

    def sort_key(item: BangumiSearchItem) -> tuple:
        name_norm = (item.name or "").strip().lower()
        exact = 1 if name_norm == keyword_norm else 0
        has_recent = 1 if item.latest_match_at is not None else 0
        latest = _as_utc(item.latest_match_at)
        latest_ts = latest.timestamp() if latest is not None else 0.0
        return (
            -exact,
            -has_recent,
            -latest_ts,
            -item.matched_episode_count,
            -relevance_of(item.name),
            name_norm,
            item.bangumi_id,
        )

    return sorted(items_by_id.values(), key=sort_key)


async def fetch_upstream_bangumi_matches(
    source: BaseDataSource,
    keyword: str,
    data_source: str = "mikan",
    *,
    cache: TTLCache | None = None,
) -> tuple[dict[str, UpstreamBangumiMatch], bool]:
    """有界翻页拉取上游单集资源并按 bangumiId 聚合；返回 (matches, upstream_has_more)。"""
    episodes: list[EpisodeInfo] = []
    upstream_has_more = False
    for page in range(1, BANGUMI_SEARCH_MAX_PAGES + 1):
        page_data = await search_episodes_cached(
            source,
            data_source,
            keyword,
            page=page,
            page_size=BANGUMI_SEARCH_UPSTREAM_PAGE_SIZE,
            cache=cache,
        )
        episodes.extend(page_data.items)
        upstream_has_more = page_data.has_more
        if not page_data.has_more or not page_data.items:
            break
    return aggregate_bangumi_matches(episodes), upstream_has_more


async def fetch_upstream_bangumi_details(
    source: BaseDataSource,
    data_source: str,
    bangumi_ids: list[str],
    *,
    limit: int = UPSTREAM_DETAIL_FILL_LIMIT,
    concurrency: int = UPSTREAM_DETAIL_CONCURRENCY,
    cache: TTLCache | None = None,
    item_timeout: float = DETAIL_FILL_ITEM_TIMEOUT_SECONDS,
    total_timeout: float = DETAIL_FILL_OVERALL_TIMEOUT_SECONDS,
) -> tuple[dict[str, BangumiInfo], int]:
    """为未入库番剧补齐详情：限制数量/并发/耗时、短 TTL 正负缓存；单项失败只降级。"""
    cache = cache or _detail_cache
    unique_ids = list(dict.fromkeys(bangumi_ids))[: max(0, limit)]
    details: dict[str, BangumiInfo] = {}
    pending: list[str] = []
    for bangumi_id in unique_ids:
        cached = cache.get((data_source, bangumi_id))
        if isinstance(cached, BangumiInfo):
            details[bangumi_id] = cached
        elif cached is _DETAIL_NOT_FOUND:
            # 命中 404 负缓存：跳过上游请求，卡片按标题信息降级展示。
            continue
        else:
            pending.append(bangumi_id)

    if not pending:
        return details, 0

    semaphore = asyncio.Semaphore(max(1, concurrency))
    failure_count = 0

    async def fetch_one(bangumi_id: str) -> tuple[str, BangumiInfo | None, bool]:
        async with semaphore:
            try:
                async with asyncio.timeout(max(0.001, item_timeout)):
                    info = await fetch_bangumi_detail_cached(source, data_source, bangumi_id, cache=cache)
            except TimeoutError:
                logger.warning(f"[Search] 番剧 {bangumi_id} 详情补齐超时，已降级展示")
                return bangumi_id, None, True
            except DataSourceError as exc:
                logger.warning(f"[Search] 番剧 {bangumi_id} 详情补齐失败，已降级展示: {exc}")
                return bangumi_id, None, True
            except Exception:
                logger.exception(f"[Search] 番剧 {bangumi_id} 详情补齐异常，已降级展示")
                return bangumi_id, None, True
            return bangumi_id, info, False

    tasks = [asyncio.create_task(fetch_one(bangumi_id)) for bangumi_id in pending]
    done, not_done = await asyncio.wait(tasks, timeout=max(0.001, total_timeout))
    for task in not_done:
        task.cancel()
    if not_done:
        await asyncio.gather(*not_done, return_exceptions=True)

    for task in done:
        try:
            bangumi_id, info, failed = task.result()
        except Exception:
            failure_count += 1
            continue
        if failed:
            failure_count += 1
        if info is not None:
            details[bangumi_id] = info
    failure_count += len(not_done)
    return details, failure_count
