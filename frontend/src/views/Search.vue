<template>
  <div class="page-container search-page">
    <div class="page-header">
      <h2>搜索</h2>
    </div>

    <div class="search-toolbar">
      <el-radio-group
        :model-value="mode"
        class="mode-switch"
        aria-label="搜索模式"
        @change="handleModeChange"
      >
        <el-radio-button value="bangumi">番剧</el-radio-button>
        <el-radio-button value="episode">单集资源</el-radio-button>
      </el-radio-group>

      <el-form class="search-form" :inline="true" @submit.prevent>
        <el-form-item class="keyword-item">
          <el-input
            v-model="keywordInput"
            class="keyword-input"
            placeholder="输入番剧名、单集标题或关键词"
            aria-label="搜索关键词"
            clearable
            @keyup.enter="handleSearch"
            @clear="handleClear"
          />
        </el-form-item>
        <el-form-item class="source-item">
          <el-select v-model="dataSource" class="source-select" aria-label="数据源">
            <el-option label="蜜柑计划" value="mikan" />
          </el-select>
        </el-form-item>
        <el-form-item class="submit-item">
          <el-button type="primary" :loading="loading" @click="handleSearch">搜索</el-button>
        </el-form-item>
      </el-form>
    </div>

    <el-alert
      v-if="warning"
      type="warning"
      :title="warning"
      :closable="false"
      show-icon
      class="search-alert"
    />

    <el-alert
      v-if="mode === 'bangumi' && truncated && !loading && !error"
      type="info"
      title="结果较多，请补充关键词"
      :closable="false"
      show-icon
      class="search-alert"
    />

    <el-alert
      v-if="mode === 'bangumi' && upstreamMoreUnaggregated && !loading && !error"
      type="info"
      title="上游单集结果超过 200 条，当前仅聚合了前 200 条单集，后续单集未计入番剧候选"
      :closable="false"
      show-icon
      class="search-alert"
    />

    <el-skeleton v-if="loading" :rows="8" animated class="search-skeleton" />

    <el-result v-else-if="error" icon="error" title="搜索失败" :sub-title="error">
      <template #extra>
        <el-button type="primary" @click="retrySearch">重试</el-button>
      </template>
    </el-result>

    <el-empty
      v-else-if="!activeKeyword"
      description="请输入番剧名、单集标题或关键词开始搜索"
    />

    <template v-else-if="mode === 'bangumi'">
      <el-empty v-if="bangumiResults.length === 0" description="未找到相关番剧" />
      <div v-else class="search-card-grid">
        <el-card
          v-for="item in bangumiResults"
          :key="item.bangumi_id"
          class="bangumi-card search-bangumi-card"
          :class="{ 'bangumi-card--gray': isGrayCard(item) }"
          shadow="hover"
          @click="openBangumiCard(item)"
        >
          <img
            :src="cardCover(item)"
            :srcset="cardSrcset(item)"
            :alt="item.name"
            class="cover"
            @error="onImgError"
          />
          <div class="info">
            <button
              type="button"
              class="name card-title-button"
              :title="item.name"
              @click.stop="openBangumiCard(item)"
            >
              {{ item.name }}
            </button>
            <div class="meta">
              <el-tag v-if="searchTypeBadgeLabel(item.type || item.update_time)" type="warning" size="small">
                {{ searchTypeBadgeLabel(item.type || item.update_time) }}
              </el-tag>
              <el-tag v-if="item.is_subscribed" type="success" size="small">已订阅</el-tag>
              <el-tag v-if="grayLabel(item)" :type="grayTagType(item)" size="small">
                {{ grayLabel(item) }}
              </el-tag>
              <el-tag v-if="item.seasons.length" type="info" size="small" class="season-tag">
                {{ formatSeasons(visibleSeasons(item)) }}
              </el-tag>
              <button
                v-if="hiddenSeasonCount(item) > 0"
                type="button"
                class="seasons-toggle"
                :aria-expanded="isSeasonsExpanded(item.bangumi_id)"
                @click.stop="toggleSeasons(item.bangumi_id)"
              >
                {{ isSeasonsExpanded(item.bangumi_id) ? '收起' : `+${hiddenSeasonCount(item)}` }}
              </button>
            </div>
            <div class="match-meta">
              <span v-if="item.matched_episode_count > 0">
                匹配 {{ item.matched_episode_count }} 个相关单集
              </span>
              <span v-else>本地番剧</span>
              <span v-if="item.latest_match_at">
                最近匹配 {{ formatBeijingTime(item.latest_match_at) }}
              </span>
            </div>
            <div class="card-actions">
              <el-button
                v-if="item.is_subscribed"
                size="small"
                type="success"
                plain
                :loading="isCardBusy(item.bangumi_id)"
                @click.stop="openSubscribedCard(item)"
              >
                已订阅
              </el-button>
              <el-button
                v-else
                size="small"
                type="primary"
                :loading="isCardBusy(item.bangumi_id)"
                @click.stop="quickSubscribe(item)"
              >
                快捷订阅
              </el-button>
            </div>
          </div>
        </el-card>
      </div>
    </template>

    <template v-else>
      <el-empty v-if="episodeResults.length === 0" description="未找到相关单集资源" />
      <template v-else>
        <div class="episode-list">
          <article v-for="item in episodeResults" :key="episodeKey(item)" class="episode-card">
            <div class="episode-main">
              <div class="episode-top">
                <button
                  v-if="hasBangumiLink(item)"
                  type="button"
                  class="bangumi-link"
                  :disabled="isCardBusy(item.bangumi_id)"
                  :title="`查看番剧 ${item.bangumi_title || item.bangumi_id}`"
                  @click="openEpisodeBangumi(item)"
                >
                  {{ item.bangumi_title || '未知番剧' }}
                  <span v-if="isCardBusy(item.bangumi_id)" class="link-loading">入库中…</span>
                </button>
                <span v-else class="bangumi-text">{{ item.bangumi_title || '未知番剧' }}</span>
                <el-tag type="info" size="small" class="subtitle-tag">
                  {{ item.subtitle_group || '未知字幕组' }}
                </el-tag>
              </div>
              <div class="episode-title">{{ item.title }}</div>
              <div class="episode-meta">
                <span v-if="item.episode_number > 0">第 {{ item.episode_number }} 集</span>
                <span>大小：{{ displaySize(item) }}</span>
                <span>发布时间：{{ formatBeijingTime(item.published_at) }}</span>
              </div>
            </div>
            <div class="episode-actions">
              <el-button v-if="item.magnet_url" size="small" type="primary" @click="copyMagnet(item)">
                复制磁力
              </el-button>
              <el-button v-if="item.torrent_url" size="small" type="success" @click="openTorrent(item)">
                下载种子
              </el-button>
              <el-button v-if="!item.magnet_url && !item.torrent_url" size="small" disabled>
                无下载
              </el-button>
            </div>
          </article>
        </div>

        <div class="load-more-bar">
          <el-alert
            v-if="loadMoreError"
            type="error"
            :title="`加载更多失败：${loadMoreError}`"
            :closable="false"
            show-icon
            class="load-more-error"
          />
          <el-button
            v-if="hasMore"
            type="primary"
            plain
            :loading="loadingMore"
            @click="loadMore"
          >
            {{ loadMoreError ? '重试加载更多' : '加载更多' }}
          </el-button>
          <span v-else class="load-more-end">已加载全部结果</span>
        </div>
      </template>
    </template>

    <SubscriptionSettingsDialog
      v-model="quickDialogVisible"
      :bangumi-id="quickTarget?.bangumiId || 0"
      :bangumi-name="quickTarget?.bangumiName"
      :groups="quickTarget?.groups || []"
      :occupied-group-ids="quickTarget?.occupiedGroupIds || []"
      :subtitle-group-options="quickTarget?.subtitleGroupOptions || []"
      @saved="handleQuickDialogSaved"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import axios from 'axios'
import { bangumiApi, groupApi, subscriptionApi } from '@/api'
import SubscriptionSettingsDialog from '@/components/SubscriptionSettingsDialog.vue'
import type {
  BangumiDetailPayload,
  BangumiSearchItem,
  BangumiSearchResponse,
  EpisodeSearchItem,
  EpisodeSearchResponse,
  SearchMode,
  Subscription,
  SubscriptionGroup,
} from '@/types'
import { coverSrcset, coverThumb } from '@/utils/cover'
import { formatSeasons, getRecentSeasons, grayState, searchTypeBadgeLabel } from '@/utils/bangumi'
import { parseSubtitleGroups } from '@/utils/filter'
import { formatBeijingTime } from '@/utils/time'

type QueryRecord = Record<string, string>

interface QuickSubscribeTarget {
  bangumiId: number
  bangumiName: string
  groups: SubscriptionGroup[]
  occupiedGroupIds: number[]
  subtitleGroupOptions: string[]
  cardKey: string
}

const EPISODE_PAGE_SIZE = 24

const route = useRoute()
const router = useRouter()

const keywordInput = ref('')
const dataSource = ref('mikan')
const mode = ref<SearchMode>('bangumi')

const loading = ref(false)
const loadingMore = ref(false)
const searched = ref(false)
const error = ref<string | null>(null)
const loadMoreError = ref<string | null>(null)
const warning = ref<string | null>(null)
const truncated = ref(false)
const upstreamMoreUnaggregated = ref(false)

const bangumiResults = ref<BangumiSearchItem[]>([])
const episodeResults = ref<EpisodeSearchItem[]>([])
const hasMore = ref(false)
const loadedPage = ref(0)
const loadedKeyword = ref('')
const loadedMode = ref<SearchMode | null>(null)

const expandedSeasons = ref<Set<string>>(new Set())
const busyCards = ref<Record<string, boolean>>({})

const quickDialogVisible = ref(false)
const quickTarget = ref<QuickSubscribeTarget | null>(null)

let requestSeq = 0
let activeController: AbortController | null = null
let routeInitialized = false
let lastRouteKeyword = ''

function queryString(value: unknown): string {
  if (typeof value === 'string') return value
  if (Array.isArray(value) && value.length > 0 && typeof value[0] === 'string') {
    return value[0]
  }
  return ''
}

const activeKeyword = computed(() => queryString(route.query.keyword).trim())
const activeMode = computed<SearchMode>(() =>
  queryString(route.query.mode) === 'episode' ? 'episode' : 'bangumi',
)
const activePage = computed(() => {
  const parsed = Number(queryString(route.query.page))
  return Number.isFinite(parsed) && parsed >= 1 ? Math.floor(parsed) : 1
})

function buildQuery(keyword: string, nextMode: SearchMode, page = 1): QueryRecord {
  const query: QueryRecord = { mode: nextMode }
  if (keyword) query.keyword = keyword
  if (nextMode === 'episode' && page > 1) query.page = String(page)
  return query
}

function isSameQuery(query: QueryRecord): boolean {
  const current = route.query
  const keys = Object.keys(query)
  if (Object.keys(current).length !== keys.length) return false
  return keys.every((key) => queryString(current[key]) === query[key])
}

async function pushQuery(query: QueryRecord): Promise<boolean> {
  if (isSameQuery(query)) return false
  await router.push({ name: 'Search', query })
  return true
}

function cancelPending(): number {
  requestSeq += 1
  if (activeController) {
    activeController.abort()
    activeController = null
  }
  return requestSeq
}

function resetSearchState() {
  searched.value = false
  error.value = null
  loadMoreError.value = null
  warning.value = null
  truncated.value = false
  upstreamMoreUnaggregated.value = false
  loading.value = false
  loadingMore.value = false
  bangumiResults.value = []
  episodeResults.value = []
  hasMore.value = false
  loadedPage.value = 0
  loadedKeyword.value = ''
  loadedMode.value = null
  expandedSeasons.value = new Set()
}

function episodeKey(item: EpisodeSearchItem): string {
  return (
    item.id ||
    item.hash ||
    item.magnet_url ||
    item.torrent_url ||
    `${item.bangumi_id || ''}|${item.title}|${item.published_at || ''}`
  )
}

function appendUniqueEpisodes(
  existing: EpisodeSearchItem[],
  incoming: EpisodeSearchItem[],
): EpisodeSearchItem[] {
  const result = [...existing]
  const seen = new Set(result.map(episodeKey))
  for (const item of incoming) {
    const key = episodeKey(item)
    if (!key || seen.has(key)) continue
    seen.add(key)
    result.push(item)
  }
  return result
}

function extractErrorMessage(err: unknown): string {
  if (axios.isAxiosError(err)) {
    if (axios.isCancel(err) || err.code === 'ERR_CANCELED') return ''
    const detail = err.response?.data?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
    return err.message || '请求失败，请稍后重试'
  }
  if (err instanceof Error && err.message) return err.message
  return '请求失败，请稍后重试'
}

async function runFullSearch(keyword: string, nextMode: SearchMode, targetPage = 1) {
  const seq = cancelPending()
  loading.value = true
  loadingMore.value = false
  searched.value = true
  error.value = null
  loadMoreError.value = null
  warning.value = null
  truncated.value = false
  upstreamMoreUnaggregated.value = false
  bangumiResults.value = []
  episodeResults.value = []
  hasMore.value = false
  loadedPage.value = 0
  loadedKeyword.value = keyword
  loadedMode.value = nextMode
  expandedSeasons.value = new Set()

  const controller = new AbortController()
  activeController = controller

  try {
    if (nextMode === 'bangumi') {
      const response = await bangumiApi.search({
        keyword,
        mode: 'bangumi',
        dataSource: dataSource.value,
        signal: controller.signal,
      })
      if (seq !== requestSeq) return
      const data = response.data as BangumiSearchResponse
      bangumiResults.value = data.items || []
      truncated.value = Boolean(data.truncated)
      upstreamMoreUnaggregated.value = Boolean(data.upstream_more_unaggregated)
      warning.value = data.warning || null
      hasMore.value = false
      loadedPage.value = 1
      return
    }

    const pagesToLoad = Math.max(1, targetPage)
    let collected: EpisodeSearchItem[] = []
    let lastResponse: EpisodeSearchResponse | null = null
    for (let page = 1; page <= pagesToLoad; page++) {
      const response = await bangumiApi.search({
        keyword,
        mode: 'episode',
        dataSource: dataSource.value,
        page,
        pageSize: EPISODE_PAGE_SIZE,
        signal: controller.signal,
      })
      if (seq !== requestSeq) return
      const data = response.data as EpisodeSearchResponse
      lastResponse = data
      collected = appendUniqueEpisodes(collected, data.items || [])
      loadedPage.value = page
      if (!data.has_more && page < pagesToLoad) break
    }
    episodeResults.value = collected
    if (lastResponse) {
      hasMore.value = lastResponse.has_more
      warning.value = lastResponse.warning || null
    }
    if (loadedPage.value === 0) loadedPage.value = pagesToLoad
    if (loadedPage.value < pagesToLoad) {
      void router.replace({
        name: 'Search',
        query: buildQuery(keyword, 'episode', loadedPage.value),
      })
    }
  } catch (err) {
    if (seq !== requestSeq) return
    error.value = extractErrorMessage(err)
  } finally {
    if (seq === requestSeq) {
      loading.value = false
      activeController = null
    }
  }
}

async function loadEpisodePage(targetPage: number, fromRoute = false) {
  if (loading.value || loadingMore.value) return
  if (targetPage < 1) return
  const seq = cancelPending()
  loadingMore.value = true
  loadMoreError.value = null
  const controller = new AbortController()
  activeController = controller

  try {
    const response = await bangumiApi.search({
      keyword: loadedKeyword.value,
      mode: 'episode',
      dataSource: dataSource.value,
      page: targetPage,
      pageSize: EPISODE_PAGE_SIZE,
      signal: controller.signal,
    })
    if (seq !== requestSeq) return
    const data = response.data as EpisodeSearchResponse
    episodeResults.value = appendUniqueEpisodes(episodeResults.value, data.items || [])
    hasMore.value = data.has_more
    if (data.warning) warning.value = data.warning
    loadedPage.value = targetPage
    if (!fromRoute) {
      await pushQuery(buildQuery(loadedKeyword.value, 'episode', targetPage))
    }
  } catch (err) {
    if (seq !== requestSeq) return
    loadMoreError.value = extractErrorMessage(err) || '加载更多失败，请稍后重试'
  } finally {
    if (seq === requestSeq) {
      loadingMore.value = false
      activeController = null
    }
  }
}

async function handleRouteState(force = false) {
  const keyword = activeKeyword.value
  const nextMode = activeMode.value
  const targetPage = nextMode === 'episode' ? activePage.value : 1
  mode.value = nextMode

  if (!routeInitialized) {
    keywordInput.value = keyword
    lastRouteKeyword = keyword
    routeInitialized = true
  } else if (keyword !== lastRouteKeyword) {
    keywordInput.value = keyword
    lastRouteKeyword = keyword
  }

  if (!keyword) {
    cancelPending()
    resetSearchState()
    return
  }

  if (
    !force &&
    keyword === loadedKeyword.value &&
    nextMode === loadedMode.value &&
    targetPage === loadedPage.value &&
    (loading.value || searched.value || error.value)
  ) {
    return
  }

  if (
    !force &&
    nextMode === 'episode' &&
    keyword === loadedKeyword.value &&
    loadedMode.value === 'episode' &&
    targetPage === loadedPage.value + 1 &&
    hasMore.value
  ) {
    await loadEpisodePage(targetPage, true)
    return
  }

  await runFullSearch(keyword, nextMode, targetPage)
}

async function handleSearch() {
  const keyword = keywordInput.value.trim()
  if (!keyword) {
    await handleClear()
    return
  }
  const query = buildQuery(keyword, mode.value, 1)
  const pushed = await pushQuery(query)
  if (!pushed) {
    await runFullSearch(keyword, mode.value, 1)
  }
}

async function handleClear() {
  keywordInput.value = ''
  const query = buildQuery('', mode.value, 1)
  const pushed = await pushQuery(query)
  if (!pushed) {
    cancelPending()
    resetSearchState()
  }
}

async function handleModeChange(value: string | number | boolean | undefined) {
  const nextMode: SearchMode = value === 'episode' ? 'episode' : 'bangumi'
  if (nextMode === mode.value) return
  mode.value = nextMode
  const keyword = keywordInput.value.trim() || activeKeyword.value
  keywordInput.value = keyword
  const query = buildQuery(keyword, nextMode, 1)
  const pushed = await pushQuery(query)
  if (!pushed) {
    if (keyword) {
      await runFullSearch(keyword, nextMode, 1)
    } else {
      cancelPending()
      resetSearchState()
    }
  }
}

async function retrySearch() {
  const keyword = activeKeyword.value
  if (!keyword) return
  await runFullSearch(keyword, activeMode.value, activeMode.value === 'episode' ? activePage.value : 1)
}

async function loadMore() {
  if (!hasMore.value || loading.value || loadingMore.value) return
  await loadEpisodePage(loadedPage.value + 1, false)
}

watch(
  () => [activeKeyword.value, activeMode.value, activePage.value] as const,
  () => {
    void handleRouteState()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  cancelPending()
})

function isCardBusy(key: string | null | undefined): boolean {
  return Boolean(key && busyCards.value[key])
}

function setCardBusy(key: string, busy: boolean) {
  busyCards.value = { ...busyCards.value, [key]: busy }
}

function applyEnsurePayloadToCard(card: BangumiSearchItem, data: BangumiDetailPayload) {
  card.local_id = data.id
  card.in_library = true
  if (data.name) card.name = data.name
  if (data.cover) card.cover = data.cover
  if (data.update_time) card.update_time = data.update_time
  if (Array.isArray(data.seasons)) card.seasons = data.seasons
  card.start_date = data.start_date ?? card.start_date
  card.source_updated_at = data.source_updated_at ?? card.source_updated_at
  card.is_gray = data.is_gray ?? card.is_gray
  card.is_unaired = Boolean(data.is_unaired)
  if (data.subtitle_groups) card.subtitle_groups = data.subtitle_groups
}

async function ensureCardInLibrary(card: BangumiSearchItem): Promise<number | null> {
  if (card.local_id) return card.local_id
  if (!card.bangumi_id || isCardBusy(card.bangumi_id)) return null
  setCardBusy(card.bangumi_id, true)
  try {
    const response = await bangumiApi.ensure(card.bangumi_id, dataSource.value)
    applyEnsurePayloadToCard(card, response.data)
    return response.data.id
  } catch {
    // 错误由拦截器提示；保留当前搜索结果，用户可再次点击重试
    return null
  } finally {
    setCardBusy(card.bangumi_id, false)
  }
}

async function ensureSourceBangumi(sourceId: string): Promise<BangumiDetailPayload | null> {
  if (isCardBusy(sourceId)) return null
  setCardBusy(sourceId, true)
  try {
    const response = await bangumiApi.ensure(sourceId, dataSource.value)
    return response.data
  } catch {
    return null
  } finally {
    setCardBusy(sourceId, false)
  }
}

async function openBangumiCard(card: BangumiSearchItem) {
  if (isCardBusy(card.bangumi_id)) return
  let localId = card.local_id
  if (!localId) {
    localId = await ensureCardInLibrary(card)
    if (!localId) return
  }
  await router.push(`/bangumi/${localId}`)
}

async function openSubscribedCard(card: BangumiSearchItem) {
  await openBangumiCard(card)
}

async function openEpisodeBangumi(item: EpisodeSearchItem) {
  if (!hasBangumiLink(item) || isCardBusy(item.bangumi_id)) return
  const data = await ensureSourceBangumi(item.bangumi_id as string)
  if (!data) return
  await router.push(`/bangumi/${data.id}`)
}

function hasBangumiLink(item: EpisodeSearchItem): boolean {
  return Boolean(item.bangumi_id && item.bangumi_id !== '0')
}

async function quickSubscribe(card: BangumiSearchItem) {
  if (card.is_subscribed) {
    await openBangumiCard(card)
    return
  }
  if (isCardBusy(card.bangumi_id)) return
  let localId = card.local_id
  if (!localId) {
    localId = await ensureCardInLibrary(card)
    if (!localId) return
  }

  setCardBusy(card.bangumi_id, true)
  try {
    const [groupsResponse, subscriptionsResponse] = await Promise.all([
      groupApi.getAll(),
      subscriptionApi.getAll({ bangumi_id: localId }),
    ])
    const groupsData = groupsResponse.data as SubscriptionGroup[]
    const existingSubscriptions = subscriptionsResponse.data as Subscription[]
    if (existingSubscriptions.length > 0) {
      card.is_subscribed = true
      card.local_id = localId
      card.in_library = true
      ElMessage.info('该番剧已在订阅中')
      return
    }
    if (groupsData.length === 0) {
      ElMessage.warning('请先在「我的订阅」创建订阅组')
      return
    }
    quickTarget.value = {
      bangumiId: localId,
      bangumiName: card.name,
      groups: groupsData,
      occupiedGroupIds: [],
      subtitleGroupOptions: parseSubtitleGroups(card.subtitle_groups),
      cardKey: card.bangumi_id,
    }
    quickDialogVisible.value = true
  } catch {
    // 错误由拦截器提示；保留搜索页结果可重试
  } finally {
    setCardBusy(card.bangumi_id, false)
  }
}

function handleQuickDialogSaved() {
  const target = quickTarget.value
  if (!target) return
  const card = bangumiResults.value.find((item) => item.bangumi_id === target.cardKey)
  if (card) {
    card.local_id = target.bangumiId
    card.in_library = true
    card.is_subscribed = true
  }
  quickDialogVisible.value = false
}

function cardCover(item: BangumiSearchItem): string {
  if (!item.cover) return '/placeholder.png'
  if (item.cover.startsWith('/api/')) return coverThumb(item.cover, 320)
  return item.cover
}

function cardSrcset(item: BangumiSearchItem): string {
  if (!item.cover || !item.cover.startsWith('/api/')) return ''
  return coverSrcset(item.cover)
}

function onImgError(event: Event) {
  const img = event.target as HTMLImageElement
  if (img.src.includes('/placeholder.png')) return
  img.removeAttribute('srcset')
  img.src = '/placeholder.png'
}

function isGrayCard(item: BangumiSearchItem): boolean {
  return grayState(item) !== null
}

function grayLabel(item: BangumiSearchItem): string {
  return grayState(item)?.label || ''
}

function grayTagType(item: BangumiSearchItem): 'warning' | 'info' {
  return grayState(item)?.kind === 'unaired' ? 'warning' : 'info'
}

function isSeasonsExpanded(id: string): boolean {
  return expandedSeasons.value.has(id)
}

function toggleSeasons(id: string) {
  const next = new Set(expandedSeasons.value)
  if (next.has(id)) {
    next.delete(id)
  } else {
    next.add(id)
  }
  expandedSeasons.value = next
}

function visibleSeasons(item: BangumiSearchItem): string[] {
  if (isSeasonsExpanded(item.bangumi_id)) return item.seasons
  return getRecentSeasons(item.seasons).visible
}

function hiddenSeasonCount(item: BangumiSearchItem): number {
  return getRecentSeasons(item.seasons).hiddenCount
}

function displaySize(item: EpisodeSearchItem): string {
  if (item.size) return item.size
  if (item.file_size && item.file_size > 0) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB']
    let value = item.file_size
    let unitIndex = 0
    while (value >= 1024 && unitIndex < units.length - 1) {
      value /= 1024
      unitIndex += 1
    }
    return `${value.toFixed(unitIndex === 0 ? 0 : 1)}${units[unitIndex]}`
  }
  return '-'
}

async function copyMagnet(item: EpisodeSearchItem) {
  if (!item.magnet_url) {
    ElMessage.warning('该结果没有磁力链接')
    return
  }
  try {
    await navigator.clipboard.writeText(item.magnet_url)
    ElMessage.success('磁力链接已复制')
  } catch {
    ElMessage.error('复制失败，请手动复制')
  }
}

function openTorrent(item: EpisodeSearchItem) {
  if (!item.torrent_url) {
    ElMessage.warning('该结果没有种子链接')
    return
  }
  window.open(item.torrent_url, '_blank', 'noopener')
}
</script>

<style scoped lang="scss">
.page-header {
  margin-bottom: 16px;

  h2 {
    margin: 0;
  }
}

.search-toolbar {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;

  .mode-switch {
    flex-shrink: 0;
  }

  .search-form {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;

    :deep(.el-form-item) {
      margin-right: 0;
      margin-bottom: 0;
    }

    .keyword-item {
      flex: 1 1 320px;
      min-width: 0;
    }

    .keyword-input {
      width: 100%;
    }

    .source-select {
      width: 130px;
    }
  }
}

.search-alert {
  margin-bottom: 12px;
}

.search-skeleton {
  margin-top: 20px;
}

.search-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 16px;
  align-items: stretch;
}

.search-bangumi-card {
  min-width: 0;

  .info {
    min-width: 0;
  }

  .card-title-button {
    display: block;
    width: 100%;
    border: 0;
    background: transparent;
    padding: 0;
    color: inherit;
    font: inherit;
    font-weight: 500;
    text-align: left;
    cursor: pointer;
    white-space: normal;
    overflow-wrap: anywhere;
    overflow: visible;
    text-overflow: clip;
    line-height: 1.4;

    &:focus-visible {
      outline: 2px solid var(--el-color-primary);
      outline-offset: 2px;
      border-radius: 2px;
    }
  }

  .match-meta {
    margin-top: 8px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 12px;
    color: #909399;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }

  .card-actions {
    margin-top: 10px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
}

.episode-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.episode-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  transition: box-shadow 0.2s;
  min-width: 0;

  &:hover {
    box-shadow: var(--el-box-shadow-light);
  }
}

.episode-main {
  flex: 1;
  min-width: 0;
}

.episode-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.bangumi-link {
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--el-color-primary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  text-align: left;
  overflow-wrap: anywhere;

  &:hover:not(:disabled) {
    text-decoration: underline;
  }

  &:disabled {
    cursor: wait;
    opacity: 0.7;
  }
}

.bangumi-text {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
  overflow-wrap: anywhere;
}

.link-loading {
  font-size: 12px;
  font-weight: 400;
  color: #909399;
}

.subtitle-tag {
  max-width: 100%;
  height: auto;
  white-space: normal;
  overflow-wrap: anywhere;
}

.episode-title {
  margin-top: 6px;
  font-size: 14px;
  line-height: 1.5;
  color: #303133;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.episode-meta {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  font-size: 12px;
  color: #909399;
}

.episode-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  flex-shrink: 0;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.load-more-bar {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.load-more-error {
  width: 100%;
}

.load-more-end {
  font-size: 13px;
  color: #909399;
}

@media (max-width: 768px) {
  .search-toolbar {
    flex-direction: column;
    align-items: stretch;

    .mode-switch {
      width: 100%;
      display: flex;

      :deep(.el-radio-button) {
        flex: 1;
      }

      :deep(.el-radio-button__inner) {
        width: 100%;
      }
    }

    .search-form {
      flex-direction: column;
      align-items: stretch;

      .keyword-item,
      .source-item,
      .submit-item {
        width: 100%;
      }

      .source-select {
        width: 100%;
      }

      .submit-item :deep(.el-button) {
        width: 100%;
      }
    }
  }

  .search-card-grid {
    grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  }

  .episode-card {
    flex-direction: column;
    align-items: stretch;
  }

  .episode-actions {
    justify-content: flex-start;
  }
}
</style>
