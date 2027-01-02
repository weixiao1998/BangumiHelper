
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.endpoints.auth import get_current_active_user
from app.core.constants import FilterMode
from app.core.database import get_async_session
from app.core.filter_utils import describe_source, filter_episodes, has_conditions, select_filter
from app.models.models import Bangumi, BangumiFilter, Episode, Subscription, SubscriptionGroup, User
from app.schemas import (
    BangumiFilterCreate,
    BangumiFilterResponse,
    BangumiFilterUpdate,
    MessageResponse,
    SubscriptionCreate,
    SubscriptionEpisodeItem,
    SubscriptionEpisodesResponse,
    SubscriptionFilteringResponse,
    SubscriptionResponse,
    SubscriptionSubtitleGroupFacet,
    SubscriptionUpdate,
)

router = APIRouter()

UNKNOWN_SUBTITLE_GROUP = "未知字幕组"
SUBSCRIPTION_EPISODES_MAX_PAGE_SIZE = 50

SUBSCRIPTION_BASE_OPTIONS = (
    selectinload(Subscription.bangumi).selectinload(Bangumi.episodes),
    # BangumiResponse.seasons 需要该关系；缺失会在响应序列化时触发懒加载 → MissingGreenlet → 500
    selectinload(Subscription.bangumi).selectinload(Bangumi.seasons),
    selectinload(Subscription.filter),
    # SubscriptionResponse.group 需要该关系；缺失会在序列化时触发懒加载 → MissingGreenlet
    selectinload(Subscription.group),
)

# 剧集工作区自己查询/分页 episodes，不在订阅查询里 selectinload 全量剧集。
SUBSCRIPTION_EPISODES_OPTIONS = (
    selectinload(Subscription.bangumi),
    selectinload(Subscription.filter),
    selectinload(Subscription.group),
)


async def _get_user_subscription(subscription_id: int, user_id: int, session: AsyncSession) -> Subscription:
    result = await session.execute(
        select(Subscription)
        .options(*SUBSCRIPTION_BASE_OPTIONS)
        .where(Subscription.id == subscription_id, Subscription.user_id == user_id)
    )
    subscription = result.scalar_one_or_none()
    if not subscription:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")
    return subscription


async def _get_user_subscription_for_episodes(
    subscription_id: int, user_id: int, session: AsyncSession
) -> Subscription:
    """与其它订阅接口一致的归属校验：非本人或不存在统一返回 404。"""
    result = await session.execute(
        select(Subscription)
        .options(*SUBSCRIPTION_EPISODES_OPTIONS)
        .where(Subscription.id == subscription_id, Subscription.user_id == user_id)
    )
    subscription = result.scalar_one_or_none()
    if not subscription:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")
    return subscription


def _normalize_subtitle_group(value: str | None) -> str | None:
    """剧集字幕组统一 trim，空白归一为 None，保证 items/facets/筛选一致。"""
    normalized = (value or "").strip()
    return normalized or None


def _subtitle_group_key(value: str | None) -> str:
    return _normalize_subtitle_group(value) or UNKNOWN_SUBTITLE_GROUP


def _resolve_subtitle_group_key(raw_value: str | None, bangumi: Bangumi | None) -> str | None:
    """把字幕组筛选参数解析成与 Episode.subtitle_group 对齐的本地分组键。

    支持字幕组名称、番剧 subtitle_groups 中的 ``id:名称`` 形式与纯数字 id；
    空 subtitle_group 归入「未知字幕组」，与本地 facet 保持一致。
    """
    if raw_value is None:
        return None
    normalized = raw_value.strip()
    if not normalized:
        return None
    if normalized == UNKNOWN_SUBTITLE_GROUP:
        return UNKNOWN_SUBTITLE_GROUP

    for part in (getattr(bangumi, "subtitle_groups", None) or "").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            group_id, group_name = part.split(":", 1)
            group_id = group_id.strip()
            group_name = group_name.strip()
            if group_name and normalized in (group_id, part, group_name):
                return _subtitle_group_key(group_name)
        elif normalized == part:
            return _subtitle_group_key(part)

    return _subtitle_group_key(normalized)


def _utc_timestamp(value: datetime | None) -> float:
    if value is None:
        return 0.0
    utc_value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return utc_value.timestamp()


def _episode_sort_key(episode: Episode) -> tuple[int, float, int]:
    """published_at DESC, id DESC；缺失发布时间排在最后。"""
    if episode.publish_time is None:
        return (1, 0.0, -(episode.id or 0))
    return (0, -_utc_timestamp(episode.publish_time), -(episode.id or 0))


def _ordered_unique_episodes(episodes: list[Episode]) -> list[Episode]:
    seen_ids: set[int] = set()
    unique: list[Episode] = []
    for episode in episodes:
        if episode.id is not None:
            if episode.id in seen_ids:
                continue
            seen_ids.add(episode.id)
        unique.append(episode)
    unique.sort(key=_episode_sort_key)
    return unique


def build_subscription_episodes_response(
    subscription: Subscription,
    episodes: list[Episode],
    *,
    scope: str = "matched",
    subtitle_group: str | None = None,
    page: int = 1,
    page_size: int = 10,
) -> SubscriptionEpisodesResponse:
    """基于本地剧集计算分页、匹配标记与字幕组分面（不访问上游）。

    过滤判定复用 ``app.core.filter_utils``：inherit 使用所属组规则，custom
    使用订阅自身规则；空规则/无规则全部匹配。inherit 时遗留的订阅自定义规则
    由 ``select_filter`` 忽略，不生效。
    """
    safe_page = max(1, int(page))
    safe_page_size = min(max(1, int(page_size)), SUBSCRIPTION_EPISODES_MAX_PAGE_SIZE)
    normalized_scope = "all" if scope == "all" else "matched"

    ordered = _ordered_unique_episodes(episodes)
    active_filter = select_filter(subscription.filter, subscription.group, subscription.filter_mode)
    matched = filter_episodes(ordered, active_filter)
    matched_ids = {episode.id for episode in matched}

    matched_total = len(matched)
    all_total = len(ordered)

    facet_counts: dict[str, list[int]] = {}
    for episode in ordered:
        key = _subtitle_group_key(episode.subtitle_group)
        counts = facet_counts.setdefault(key, [0, 0])
        counts[0] += 1
        if episode.id in matched_ids:
            counts[1] += 1

    facets = [
        SubscriptionSubtitleGroupFacet(
            subtitle_group=name,
            total_count=all_count,
            matched_count=matched_count,
        )
        for name, (all_count, matched_count) in sorted(
            facet_counts.items(), key=lambda item: (-item[1][0], item[0])
        )
    ]

    group_key = _resolve_subtitle_group_key(subtitle_group, subscription.bangumi)
    scoped = matched if normalized_scope == "matched" else ordered
    if group_key is not None:
        scoped = [episode for episode in scoped if _subtitle_group_key(episode.subtitle_group) == group_key]

    total = len(scoped)
    start = (safe_page - 1) * safe_page_size
    page_episodes = scoped[start : start + safe_page_size]
    has_more = start + len(page_episodes) < total

    items = [
        SubscriptionEpisodeItem(
            id=episode.id,
            title=episode.title,
            subtitle_group=_normalize_subtitle_group(episode.subtitle_group),
            file_size=episode.file_size,
            published_at=episode.publish_time,
            magnet_url=episode.magnet_url,
            torrent_url=episode.torrent_url,
            matches_rules=episode.id in matched_ids,
        )
        for episode in page_episodes
    ]

    return SubscriptionEpisodesResponse(
        items=items,
        total=total,
        page=safe_page,
        page_size=safe_page_size,
        has_more=has_more,
        matched_total=matched_total,
        all_total=all_total,
        subtitle_groups=facets,
    )


@router.get("", response_model=list[SubscriptionResponse])
async def get_subscriptions(
    group_id: int | None = Query(default=None, description="只看某个订阅组"),
    bangumi_id: int | None = Query(default=None, description="只看某部番剧在各组的订阅"),
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    stmt = (
        select(Subscription)
        .options(*SUBSCRIPTION_BASE_OPTIONS)
        .where(Subscription.user_id == current_user.id)
    )
    if group_id is not None:
        stmt = stmt.where(Subscription.group_id == group_id)
    if bangumi_id is not None:
        stmt = stmt.where(Subscription.bangumi_id == bangumi_id)

    result = await session.execute(stmt)
    return result.scalars().all()


@router.post("", response_model=SubscriptionResponse, status_code=status.HTTP_201_CREATED)
async def create_subscription(
    subscription_create: SubscriptionCreate,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    bangumi_result = await session.execute(select(Bangumi).where(Bangumi.id == subscription_create.bangumi_id))
    bangumi = bangumi_result.scalar_one_or_none()

    if not bangumi:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="番剧不存在")

    group_result = await session.execute(
        select(SubscriptionGroup).where(
            SubscriptionGroup.id == subscription_create.group_id,
            SubscriptionGroup.user_id == current_user.id,
        )
    )
    if group_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅组不存在")

    dup_result = await session.execute(
        select(Subscription).where(
            Subscription.group_id == subscription_create.group_id,
            Subscription.bangumi_id == subscription_create.bangumi_id,
        )
    )
    if dup_result.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该订阅组已经订阅了这部番剧")

    filter_fields = subscription_create.model_dump(exclude_unset=True)
    filter_field_names = {
        "include_keywords",
        "exclude_keywords",
        "subtitle_groups",
        "language",
        "regex_pattern",
        "min_episode",
        "max_episode",
    }
    filter_fields = {k: v for k, v in filter_fields.items() if k in filter_field_names and v is not None}

    # 未显式指定时按是否提供了过滤条件推断：有=自定义，无=继承组默认规则。
    # 自定义模式下允许不带任何条件：表示"这个订阅不做过滤"。
    mode = subscription_create.filter_mode or (FilterMode.CUSTOM if filter_fields else FilterMode.INHERIT)
    if mode == FilterMode.INHERIT and filter_fields:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="继承订阅组默认规则时不应提交自定义过滤条件",
        )

    subscription = Subscription(
        user_id=current_user.id,
        group_id=subscription_create.group_id,
        bangumi_id=subscription_create.bangumi_id,
        filter_mode=mode,
    )

    session.add(subscription)
    await session.flush()

    if filter_fields:
        session.add(
            BangumiFilter(
                user_id=current_user.id,
                subscription_id=subscription.id,
                bangumi_name=bangumi.name,
                **filter_fields,
            )
        )

    await session.commit()

    created_result = await session.execute(
        select(Subscription)
        .options(*SUBSCRIPTION_BASE_OPTIONS)
        .where(Subscription.id == subscription.id)
    )
    return created_result.scalar_one()


@router.put("/{subscription_id}", response_model=SubscriptionResponse)
async def update_subscription(
    subscription_id: int,
    subscription_update: SubscriptionUpdate,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)

    update_data = subscription_update.model_dump(exclude_unset=True)

    target_group_id = update_data.pop("group_id", None)
    if target_group_id is not None and target_group_id != subscription.group_id:
        target_group_result = await session.execute(
            select(SubscriptionGroup).where(
                SubscriptionGroup.id == target_group_id,
                SubscriptionGroup.user_id == current_user.id,
            )
        )
        if target_group_result.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅组不存在")

        dup_result = await session.execute(
            select(Subscription.id).where(
                Subscription.group_id == target_group_id,
                Subscription.bangumi_id == subscription.bangumi_id,
            )
        )
        if dup_result.scalar_one_or_none() is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标订阅组已订阅该番剧")

        subscription.group_id = target_group_id

    for field, value in update_data.items():
        setattr(subscription, field, value)

    await session.commit()

    # 重新查询并带全关系，避免响应序列化访问 group 时触发懒加载。
    # populate_existing 必须有：移动订阅组后 session 里仍缓存着旧的 group 关系，
    # 不加会把旧组返回给前端，直到下次刷新页面才正确。
    updated_result = await session.execute(
        select(Subscription)
        .options(*SUBSCRIPTION_BASE_OPTIONS)
        .where(Subscription.id == subscription.id)
        .execution_options(populate_existing=True)
    )
    return updated_result.scalar_one()


@router.delete("/{subscription_id}", response_model=MessageResponse)
async def delete_subscription(
    subscription_id: int,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    result = await session.execute(
        select(Subscription).where(Subscription.id == subscription_id, Subscription.user_id == current_user.id)
    )
    subscription = result.scalar_one_or_none()

    if not subscription:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")

    await session.delete(subscription)
    await session.commit()

    return MessageResponse(message="取消订阅成功")


@router.get("/{subscription_id}/filtering", response_model=SubscriptionFilteringResponse)
async def get_subscription_filtering(
    subscription_id: int,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """返回该订阅当前生效的过滤规则来源与命中的剧集 id。

    过滤判定只在后端实现一处，前端据此置灰/标记，避免两端逻辑漂移
    （历史上详情页复制过一份判定，必须避免两端漂移）。
    """
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)

    active_filter = select_filter(subscription.filter, subscription.group, subscription.filter_mode)

    episodes_result = await session.execute(
        select(Episode).where(Episode.bangumi_id == subscription.bangumi_id)
    )
    episodes = list(episodes_result.scalars().all())
    matched = filter_episodes(episodes, active_filter)

    return SubscriptionFilteringResponse(
        filter_mode=subscription.filter_mode,
        active_source=describe_source(subscription.filter, subscription.group, subscription.filter_mode),
        group_filter_available=has_conditions(subscription.group),
        active_subtitle_groups=active_filter.subtitle_groups if active_filter else None,
        matched_episode_ids=[ep.id for ep in matched],
    )


@router.get("/{subscription_id}/episodes", response_model=SubscriptionEpisodesResponse)
async def get_subscription_episodes(
    subscription_id: int,
    scope: Literal["matched", "all"] = Query(
        default="matched",
        description="matched=仅当前生效规则命中项；all=本地全部剧集（含 matches_rules 标记）",
    ),
    subtitle_group: str | None = Query(
        default=None,
        description="按字幕组名称/番剧字幕组 id 过滤；省略为全部字幕组",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=SUBSCRIPTION_EPISODES_MAX_PAGE_SIZE),
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """只读查询订阅番剧的本地剧集，绝不访问蜜柑或触发上游抓取。

    长番总数/字幕组分面/规则命中均在服务端基于本地库完成，分页只返回请求切片。
    匹配判定复用 filter_utils，前端不复制过滤逻辑。
    """
    subscription = await _get_user_subscription_for_episodes(subscription_id, current_user.id, session)
    episodes_result = await session.execute(
        select(Episode).where(Episode.bangumi_id == subscription.bangumi_id)
    )
    episodes = list(episodes_result.scalars().all())
    return build_subscription_episodes_response(
        subscription,
        episodes,
        scope=scope,
        subtitle_group=subtitle_group,
        page=page,
        page_size=page_size,
    )


@router.get("/{subscription_id}/filter", response_model=BangumiFilterResponse | None)
async def get_filter(
    subscription_id: int,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)
    return subscription.filter


@router.post("/{subscription_id}/filter", response_model=BangumiFilterResponse, status_code=status.HTTP_201_CREATED)
async def create_filter(
    subscription_id: int,
    filter_create: BangumiFilterCreate,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)

    if subscription.filter:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="过滤器已存在，请使用更新接口")

    filter_obj = BangumiFilter(
        user_id=current_user.id,
        subscription_id=subscription.id,
        bangumi_name=subscription.bangumi.name,
        include_keywords=filter_create.include_keywords,
        exclude_keywords=filter_create.exclude_keywords,
        subtitle_groups=filter_create.subtitle_groups,
        language=filter_create.language,
        regex_pattern=filter_create.regex_pattern,
        min_episode=filter_create.min_episode,
        max_episode=filter_create.max_episode,
    )

    session.add(filter_obj)
    # 新建规则即视为用户想让它生效，直接切到自定义模式
    subscription.filter_mode = FilterMode.CUSTOM
    await session.commit()
    await session.refresh(filter_obj)

    return filter_obj


@router.put("/{subscription_id}/filter", response_model=BangumiFilterResponse)
async def update_filter(
    subscription_id: int,
    filter_update: BangumiFilterUpdate,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)

    if not subscription.filter:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="过滤器不存在，请先创建")

    update_data = filter_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(subscription.filter, field, value)

    await session.commit()
    await session.refresh(subscription.filter)

    return subscription.filter


@router.delete("/{subscription_id}/filter", response_model=MessageResponse)
async def delete_filter(
    subscription_id: int,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    subscription = await _get_user_subscription(subscription_id, current_user.id, session)

    if not subscription.filter:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="过滤器不存在")

    await session.delete(subscription.filter)
    # 规则没了就无法再"自定义"，回落到继承订阅组默认规则
    subscription.filter_mode = FilterMode.INHERIT
    await session.commit()

    return MessageResponse(message="过滤器已删除")
