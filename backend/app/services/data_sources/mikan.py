import re
from urllib.parse import quote, urljoin

import aiohttp

from app.core.utils import normalize_utc_second, parse_utc_datetime
from app.services.data_sources.base import (
    BangumiInfo,
    BaseDataSource,
    DataSourceError,
    EpisodeInfo,
    EpisodePage,
    EpisodeSearchPage,
    normalize_season_entries,
)

API_PAGE_SIZE = 100
# 分页硬上限：避免上游异常 hasMore 或调用方传入极大 max_page 导致无界请求。
MAX_CALENDAR_PAGES = 20
MAX_EPISODE_PAGES = 50
DEFAULT_EPISODE_MAX_PAGES = 3

CN_WEEK_MAP = {
    "星期日": "Sun",
    "星期一": "Mon",
    "星期二": "Tue",
    "星期三": "Wed",
    "星期四": "Thu",
    "星期五": "Fri",
    "星期六": "Sat",
    "剧场版": "Movie",
    "OVA": "OVA",
}

_SIZE_PATTERN = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTPE]?i?B)\s*$", re.IGNORECASE)
_SIZE_MULTIPLIERS = {
    "B": 1,
    "KB": 1024,
    "MB": 1024**2,
    "GB": 1024**3,
    "TB": 1024**4,
    "PB": 1024**5,
    "EB": 1024**6,
}


def parse_episode_number(title: str) -> int:
    patterns = [
        r"\[(\d{1,3})(?:v\d)?(?:\s*END)?\]",
        r"第(\d{1,3})[话集]",
        r"EP?(\d{1,3})",
        r"(\d{1,3})\s*(?:END|Fin)",
        r"S\d+E(\d{1,3})",
    ]

    for pattern in patterns:
        match = re.search(pattern, title, re.IGNORECASE)
        if match:
            return int(match.group(1))

    numbers = re.findall(r"\d{2,3}", title)
    if numbers:
        for num in numbers:
            n = int(num)
            if 1 <= n <= 1000:
                return n

    return 0


def map_update_time(content_type: str | None, day_of_week: str | None) -> str:
    """把蜜柑 type/dayOfWeek 映射为前端日历分组键。

    TV 按 dayOfWeek 分到星期；剧场版/OVA/WEB 各自独立分组（Movie/OVA/WEB），
    不再被旧 HTML 的 dayOfWeek 字段混淆（API 的剧场版 dayOfWeek 仍是星期日）。
    """
    type_lower = (content_type or "").strip().lower()
    if type_lower in ("剧场版", "movie"):
        return "Movie"
    if type_lower == "ova":
        return "OVA"
    if type_lower == "web":
        return "WEB"
    return CN_WEEK_MAP.get((day_of_week or "").strip(), "Unknown")


def parse_size_bytes(value: str | int | float | None) -> float | None:
    """把 API 的 size 字符串（如 9.6GB / 234.8MB）解析为字节数。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _SIZE_PATTERN.match(str(value))
    if not match:
        return None
    multiplier = _SIZE_MULTIPLIERS.get(match.group(2).upper().replace("I", ""))
    if multiplier is None:
        return None
    return float(match.group(1)) * multiplier


def _safe_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _episode_resource_key(item: dict) -> str | None:
    raw_hash = item.get("hash")
    if raw_hash is not None and str(raw_hash).strip():
        return f"hash:{str(raw_hash).strip()}"
    raw_id = item.get("id")
    if raw_id is not None and str(raw_id).strip():
        return f"id:{str(raw_id).strip()}"
    for field in ("magnetUrl", "torrentUrl"):
        value = item.get(field)
        if value is not None and str(value).strip():
            return f"{field}:{str(value).strip()}"
    return None


class MikanDataSource(BaseDataSource):
    def __init__(self, cfg):
        super().__init__(cfg)
        site_base = (cfg.mikan_url or "https://mikanani.me").rstrip("/")
        if site_base.endswith("/api/v1"):
            site_base = site_base[: -len("/api/v1")]
        self.base_url = site_base
        self.api_base_url = f"{self.base_url}/api/v1"
        self._session: aiohttp.ClientSession | None = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector()
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30),
                connector=connector,
            )
        return self._session

    async def _get_json(
        self, path: str, params: dict | None = None, *, allow_404: bool = False
    ) -> dict | None:
        url = f"{self.api_base_url}/{path.lstrip('/')}"
        try:
            async with self.session.get(url, params=params) as response:
                status_code = response.status
                if status_code == 404 and allow_404:
                    return None
                if status_code < 200 or status_code >= 300:
                    body = await response.text()
                    snippet = (body or "").strip().replace("\n", " ")[:200]
                    detail = f" - {snippet}" if snippet else ""
                    raise DataSourceError(f"蜜柑 API 请求失败（HTTP {status_code}）: {url}{detail}")
                try:
                    data = await response.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError) as exc:
                    raise DataSourceError(f"蜜柑 API 响应不是有效 JSON: {url}") from exc
                if not isinstance(data, dict):
                    raise DataSourceError(f"蜜柑 API 响应格式异常: {url}")
                return data
        except DataSourceError:
            raise
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise DataSourceError(f"蜜柑 API 网络请求失败: {exc}") from exc

    async def _get_paginated(
        self, path: str, params: dict | None = None, *, max_pages: int | None = None
    ) -> list[dict]:
        """按 page/pageSize/hasMore 取完分页结果并按 id 去重。

        蜜柑季度接口通常一次返回整季（hasMore=false），此循环兼容未来/其他部署
        真正分页返回的情况。默认最多取 ``MAX_CALENDAR_PAGES`` 页；显式传入的页数
        也会被限制在 1..``MAX_EPISODE_PAGES``，避免无界上游请求。
        搜索保持单独只取 page=1、pageSize=100。
        """
        items: list[dict] = []
        seen: set[tuple] = set()
        page = 1
        if max_pages is None:
            page_limit = MAX_CALENDAR_PAGES
        else:
            page_limit = max(1, min(int(max_pages), MAX_EPISODE_PAGES))
        while page <= page_limit:
            query = dict(params or {})
            query["page"] = page
            query["pageSize"] = API_PAGE_SIZE
            data = await self._get_json(path, query)
            page_items = data.get("items") if data else None
            if not isinstance(page_items, list):
                page_items = []

            added = False
            for item in page_items:
                if not isinstance(item, dict):
                    continue
                item_id = item.get("id")
                key = ("id", str(item_id)) if item_id is not None else ("item", len(items), page)
                if key in seen:
                    continue
                seen.add(key)
                items.append(item)
                added = True

            if not data or not data.get("hasMore") or not page_items or not added:
                break
            page += 1
        return items

    def _parse_bangumi_info(
        self,
        item: dict,
        *,
        fallback_year: int | None = None,
        fallback_season: str | None = None,
    ) -> BangumiInfo | None:
        bangumi_id = str(item.get("id") or "").strip()
        name = str(item.get("title") or "").strip()
        if not bangumi_id or not name:
            return None

        cover_value = item.get("coverUrl") or item.get("cover")
        cover = urljoin(f"{self.base_url}/", str(cover_value)) if cover_value else None
        # updatedAt 用于 MySQL DATETIME(0) 的 source_updated_at / pending 比较，统一秒级归一化。
        updated_at = normalize_utc_second(parse_utc_datetime(item.get("updatedAt")))
        start_date = parse_utc_datetime(item.get("startDate"))

        return BangumiInfo(
            name=name,
            keyword=bangumi_id,
            cover=cover,
            update_time=map_update_time(item.get("type"), item.get("dayOfWeek")),
            data_source="mikan",
            description=item.get("description"),
            year=fallback_year,
            season=fallback_season,
            seasons=normalize_season_entries(item.get("seasons"), fallback_year, fallback_season),
            start_date=start_date,
            source_updated_at=updated_at,
            is_gray=updated_at is None,
        )

    async def fetch_bangumi_calendar(self, year: int | None = None, season: str | None = None) -> list[BangumiInfo]:
        params: dict[str, object] = {}
        if year is not None and season is not None:
            params = {"year": year, "season": season}
        items = await self._get_paginated("/bangumi", params)

        bangumi_list: list[BangumiInfo] = []
        for item in items:
            info = self._parse_bangumi_info(item, fallback_year=year, fallback_season=season)
            if info is not None:
                bangumi_list.append(info)
        return bangumi_list

    async def fetch_single_bangumi(self, bangumi_id: str) -> BangumiInfo | None:
        path = f"/bangumi/{quote(str(bangumi_id), safe='')}"
        data = await self._get_json(path, allow_404=True)
        if not data:
            return None

        info = self._parse_bangumi_info(data)
        if info is None:
            return None

        group_parts: list[str] = []
        subtitle_groups = data.get("subtitleGroups") or []
        if isinstance(subtitle_groups, list):
            for group in subtitle_groups:
                if not isinstance(group, dict):
                    continue
                group_id, group_name = group.get("id"), group.get("name")
                if group_id is not None and group_name:
                    group_parts.append(f"{group_id}:{str(group_name).strip()}")
        info.subtitle_groups = ",".join(group_parts) if group_parts else None
        return info

    @staticmethod
    def _parse_episode(item: dict) -> EpisodeInfo | None:
        title = str(item.get("title") or "").strip()
        if not title:
            return None
        subtitle_group = item.get("subtitleGroupName")
        raw_id = item.get("id")
        raw_hash = item.get("hash")
        hash_value = str(raw_hash).strip() if raw_hash is not None and str(raw_hash).strip() else None
        resource_id = hash_value or (str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else None)
        raw_bangumi_id = item.get("bangumiId")
        bangumi_id = (
            str(raw_bangumi_id).strip()
            if raw_bangumi_id is not None and str(raw_bangumi_id).strip()
            else None
        )
        raw_bangumi_title = item.get("bangumiTitle")
        bangumi_title = (
            str(raw_bangumi_title).strip()
            if raw_bangumi_title is not None and str(raw_bangumi_title).strip()
            else None
        )
        raw_subtitle_group_id = item.get("subtitleGroupId")
        subtitle_group_id = (
            str(raw_subtitle_group_id).strip()
            if raw_subtitle_group_id is not None and str(raw_subtitle_group_id).strip()
            else None
        )
        raw_size = item.get("size")
        size_text = str(raw_size).strip() if raw_size is not None and str(raw_size).strip() else None
        return EpisodeInfo(
            title=title,
            episode_number=parse_episode_number(title),
            torrent_url=item.get("torrentUrl") or None,
            magnet_url=item.get("magnetUrl") or None,
            file_size=parse_size_bytes(raw_size),
            subtitle_group=str(subtitle_group).strip() if subtitle_group else None,
            publish_time=parse_utc_datetime(item.get("publishedAt")),
            resource_id=resource_id,
            hash=hash_value,
            bangumi_id=bangumi_id,
            bangumi_title=bangumi_title,
            subtitle_group_id=subtitle_group_id,
            size_text=size_text,
        )

    def _parse_episode_page(
        self,
        data: dict | None,
        *,
        requested_page: int,
        requested_page_size: int,
    ) -> EpisodePage:
        raw_items = data.get("items") if data else None
        if not isinstance(raw_items, list):
            raw_items = []

        items: list[EpisodeInfo] = []
        seen: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            key = _episode_resource_key(item)
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            info = self._parse_episode(item)
            if info is not None:
                items.append(info)

        raw_total = data.get("total") if data else None
        total = _safe_int(raw_total, 0)

        raw_has_more = data.get("hasMore") if data else None
        if isinstance(raw_has_more, bool):
            has_more = raw_has_more
        elif raw_total is not None:
            has_more = requested_page * requested_page_size < total
        else:
            has_more = len(raw_items) >= requested_page_size and bool(items)

        return EpisodePage(
            items=items,
            page=requested_page,
            page_size=requested_page_size,
            total=total,
            has_more=has_more,
        )

    async def fetch_episode_page(
        self, bangumi_id: str, page: int = 1, page_size: int = API_PAGE_SIZE
    ) -> EpisodePage:
        """获取剧集列表的单页结果及 hasMore/total/pages 元数据。"""
        safe_page = max(1, min(int(page), MAX_EPISODE_PAGES))
        safe_page_size = max(1, min(int(page_size), API_PAGE_SIZE))
        path = f"/bangumi/{quote(str(bangumi_id), safe='')}/episodes"
        data = await self._get_json(
            path,
            {"page": safe_page, "pageSize": safe_page_size},
        )
        return self._parse_episode_page(
            data,
            requested_page=safe_page,
            requested_page_size=safe_page_size,
        )

    async def fetch_episode_of_bangumi(
        self, bangumi_id: str, max_page: int = DEFAULT_EPISODE_MAX_PAGES
    ) -> list[EpisodeInfo]:
        if max_page is None:
            page_limit = MAX_EPISODE_PAGES
        else:
            page_limit = max(1, min(int(max_page), MAX_EPISODE_PAGES))

        episodes: list[EpisodeInfo] = []
        seen: set[str] = set()
        for page in range(1, page_limit + 1):
            page_data = await self.fetch_episode_page(bangumi_id, page=page)
            added = False
            for info in page_data.items:
                key = info.resource_id or info.title
                if key in seen:
                    continue
                seen.add(key)
                episodes.append(info)
                added = True
            if not page_data.has_more or not page_data.items or not added:
                break
        return episodes

    async def search_by_keyword(self, keyword: str, count: int = 3) -> list[EpisodeInfo]:
        # 保持现有搜索列表语义：固定第一页 100 条；count 仅保留旧接口签名，实际不使用
        data = await self._get_json("/search", {"q": keyword, "page": 1, "pageSize": API_PAGE_SIZE})
        items = data.get("items") if data else None
        if not isinstance(items, list):
            return []

        episodes: list[EpisodeInfo] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            info = self._parse_episode(item)
            if info is not None:
                episodes.append(info)
        return episodes

    async def search_episodes(
        self, keyword: str, page: int = 1, page_size: int = 24
    ) -> EpisodeSearchPage:
        """按 page/pageSize 搜索单集资源，保留 bangumiId/bangumiTitle/hash 等真实字段。"""
        safe_page = max(1, int(page))
        safe_page_size = max(1, int(page_size))
        data = await self._get_json(
            "/search",
            {"q": keyword, "page": safe_page, "pageSize": safe_page_size},
        )
        raw_items = data.get("items") if data else None
        if not isinstance(raw_items, list):
            raw_items = []

        items: list[EpisodeInfo] = []
        seen: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            key = _episode_resource_key(item)
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            info = self._parse_episode(item)
            if info is not None:
                items.append(info)

        raw_total = data.get("total") if data else None
        total = _safe_int(raw_total, len(items))
        response_page = max(1, _safe_int(data.get("page") if data else None, safe_page))
        response_page_size = max(1, _safe_int(data.get("pageSize") if data else None, safe_page_size))
        raw_has_more = data.get("hasMore") if data else None
        if isinstance(raw_has_more, bool):
            has_more = raw_has_more
        else:
            has_more = response_page * response_page_size < total

        return EpisodeSearchPage(
            items=items,
            total=total,
            page=response_page,
            page_size=response_page_size,
            has_more=has_more,
        )

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
