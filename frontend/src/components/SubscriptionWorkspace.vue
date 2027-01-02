<template>
  <div class="ws" :class="{ 'ws--mobile': mobile }" @click.stop>
    <header
      class="ws-header"
      :class="{ 'ws-header--mobile': mobile }"
    >
      <el-tooltip v-if="mobile" content="收起" placement="bottom" :trigger-keys="[]">
        <button
          type="button"
          class="ws-collapse-btn ws-collapse-btn--back"
          aria-label="收起订阅详情"
          @click="emit('close')"
        >
          <el-icon><ArrowLeft /></el-icon>
        </button>
      </el-tooltip>

      <div class="ws-header__text">
        <div class="ws-title-row">
          <router-link
            class="ws-title"
            :to="`/bangumi/${subscription.bangumi.id}`"
            :title="subscription.bangumi.name"
          >
            <span class="ws-title__text">{{ subscription.bangumi.name }}</span>
            <el-icon class="ws-title__icon" aria-hidden="true"><TopRight /></el-icon>
          </router-link>
          <span class="ws-group-chip" :title="groupName">{{ groupName }}</span>
          <span class="ws-status-text" :class="{ 'ws-status-text--paused': status === 0 }">
            {{ status === 0 ? '已暂停' : '启用' }}
          </span>
        </div>
        <p v-if="secondaryMeta" class="ws-submeta">{{ secondaryMeta }}</p>
      </div>

      <el-tooltip v-if="!mobile" content="收起" placement="bottom" :trigger-keys="[]">
        <button
          type="button"
          class="ws-collapse-btn"
          aria-label="收起订阅详情"
          @click="emit('close')"
        >
          <el-icon><ArrowUp /></el-icon>
        </button>
      </el-tooltip>
    </header>

    <div class="ws-scroll" :class="{ 'ws-scroll--mobile': mobile }">
      <div class="ws-rulebar">
        <div class="ws-status-control">
          <span class="ws-label">订阅状态</span>
          <el-switch
            :model-value="status === 1"
            :loading="statusPending"
            :disabled="statusPending || deletePending"
            aria-label="订阅启用状态"
            @change="handleStatusChange"
          />
          <span class="ws-status-value" :class="{ 'ws-status-value--paused': status === 0 }">
            {{ status === 0 ? '已暂停' : '启用' }}
          </span>
        </div>

        <p v-if="groupPaused" class="ws-group-paused" role="status">
          <el-icon aria-hidden="true"><WarningFilled /></el-icon>
          <span>所属组已暂停，组 RSS 暂不可用</span>
        </p>

        <div class="ws-rule-info">
          <div class="ws-rule-heading">
            <span class="ws-rule-source">生效规则：{{ ruleSourceLabel }}</span>
            <span v-if="staleCustomRule" class="ws-stale-hint">自定义规则已保存但不生效</span>
            <el-button
              :id="editRulesButtonId"
              class="ws-edit-btn"
              :disabled="statusPending || deletePending"
              @click="emit('edit-rules')"
            >
              <el-icon aria-hidden="true"><Edit /></el-icon>
              <span>编辑规则</span>
            </el-button>
          </div>
          <FilterRuleSummary :rule="activeRule" />
        </div>
      </div>

      <div class="ws-body">
        <aside class="ws-groups" aria-label="字幕组筛选">
          <div class="ws-group-list" role="group" aria-label="字幕组">
            <button
              type="button"
              class="ws-group-item"
              :class="{ active: selectedSubtitleGroup === '' }"
              :aria-pressed="selectedSubtitleGroup === ''"
              @click="selectSubtitleGroup('')"
            >
              <span class="ws-group-name">全部字幕组</span>
              <span class="ws-group-count">{{ allGroupsCount }}</span>
            </button>
            <button
              v-for="facet in facets"
              :key="facet.subtitle_group"
              type="button"
              class="ws-group-item"
              :class="{ active: selectedSubtitleGroup === facet.subtitle_group }"
              :aria-pressed="selectedSubtitleGroup === facet.subtitle_group"
              @click="selectSubtitleGroup(facet.subtitle_group)"
            >
              <span class="ws-group-name" :title="facet.subtitle_group">{{ facet.subtitle_group }}</span>
              <span class="ws-group-count">{{ facetCount(facet) }}</span>
            </button>
          </div>

          <div v-if="!mobile" class="ws-danger ws-danger--desktop">
            <button
              type="button"
              class="ws-danger-link"
              :disabled="deletePending || statusPending"
              :aria-busy="deletePending"
              @click="handleUnsubscribe"
            >
              <el-icon aria-hidden="true"><Delete /></el-icon>
              <span>{{ deletePending ? '取消中…' : '取消订阅' }}</span>
            </button>
          </div>
        </aside>

        <div class="ws-main">
          <div class="ws-list-head">
            <div class="ws-tabs" role="tablist" aria-label="剧集范围">
              <button
                :id="scopeTabId('matched')"
                type="button"
                role="tab"
                class="ws-tab"
                :class="{ active: scope === 'matched' }"
                :aria-selected="scope === 'matched'"
                :aria-controls="episodesPanelId"
                :tabindex="scope === 'matched' ? 0 : -1"
                @click="selectScope('matched')"
              >
                符合规则
                <span class="ws-tab-count">{{ matchedTotal }}</span>
              </button>
              <button
                :id="scopeTabId('all')"
                type="button"
                role="tab"
                class="ws-tab"
                :class="{ active: scope === 'all' }"
                :aria-selected="scope === 'all'"
                :aria-controls="episodesPanelId"
                :tabindex="scope === 'all' ? 0 : -1"
                @click="selectScope('all')"
              >
                全部剧集
                <span class="ws-tab-count">{{ allTotal }}</span>
              </button>
            </div>
            <span class="ws-total">共 {{ total }} 条</span>
          </div>

          <div
            :id="episodesPanelId"
            class="ws-list"
            role="tabpanel"
            :aria-labelledby="scope === 'matched' ? scopeTabId('matched') : scopeTabId('all')"
            :aria-busy="tableLoading || loadingMore"
          >
            <div v-if="copyError" class="ws-inline-error" role="alert">
              <span>{{ copyError }}</span>
              <button type="button" class="ws-inline-error__close" aria-label="关闭提示" @click="copyError = ''">
                <el-icon><Close /></el-icon>
              </button>
            </div>

            <div v-if="tableLoading" class="ws-skeleton" aria-label="正在加载剧集" aria-live="polite">
              <div v-for="row in 4" :key="row" class="ws-skeleton__row">
                <span class="ws-skeleton__title"></span>
                <span class="ws-skeleton__meta"></span>
                <span class="ws-skeleton__meta ws-skeleton__meta--short"></span>
                <span class="ws-skeleton__action"></span>
              </div>
            </div>

            <div v-else-if="listError" class="ws-state ws-state--error" role="alert">
              <el-icon class="ws-state__icon" aria-hidden="true"><WarningFilled /></el-icon>
              <p class="ws-state__title">剧集列表加载失败</p>
              <p class="ws-state__desc">本地剧集暂时无法读取，订阅与规则不受影响。</p>
              <button type="button" class="ws-state__btn" @click="fetchEpisodes()">重试</button>
            </div>

            <div v-else-if="localEmpty" class="ws-state">
              <el-icon class="ws-state__icon" aria-hidden="true"><Film /></el-icon>
              <p class="ws-state__title">尚未同步到剧集</p>
              <p class="ws-state__desc">从蜜柑计划刷新该番剧的本地剧集后即可在这里查看与筛选。</p>
              <p v-if="refreshError" class="ws-state__error" role="alert">{{ refreshError }}</p>
              <button
                type="button"
                class="ws-state__btn ws-state__btn--primary"
                :disabled="refreshLoading"
                :aria-busy="refreshLoading"
                @click="handleRefreshEpisodes"
              >
                <el-icon v-if="refreshLoading" class="is-loading" aria-hidden="true"><Loading /></el-icon>
                <span>{{ refreshError ? '重试刷新' : '刷新剧集' }}</span>
              </button>
            </div>

            <div v-else-if="matchedEmpty" class="ws-state">
              <el-icon class="ws-state__icon" aria-hidden="true"><Filter /></el-icon>
              <p class="ws-state__title">当前规则没有命中剧集</p>
              <p class="ws-state__desc">本地已有 {{ allTotal }} 条剧集，但当前生效规则没有匹配到它们。</p>
              <button type="button" class="ws-state__btn ws-state__btn--primary" @click="viewAllEpisodes">
                查看全部剧集
              </button>
            </div>

            <div v-else-if="emptySubtitleGroup" class="ws-state">
              <p class="ws-state__title">该字幕组下暂无剧集</p>
              <button type="button" class="ws-state__btn" @click="selectSubtitleGroup('')">
                查看全部字幕组
              </button>
            </div>

            <template v-else>
              <div class="ws-table-head" aria-hidden="true">
                <span class="ws-head ws-head--title">单集标题</span>
                <span class="ws-head ws-head--group">字幕组</span>
                <span class="ws-head ws-head--size">大小</span>
                <span class="ws-head ws-head--time">发布时间</span>
                <span class="ws-head ws-head--actions">操作</span>
              </div>

              <div class="ws-rows">
                <div
                  v-for="item in items"
                  :key="item.id"
                  class="ws-row"
                  :class="{ 'ws-row--filtered': scope === 'all' && !item.matches_rules }"
                >
                  <div class="ws-cell ws-cell--title">
                    <span v-if="scope === 'all' && !item.matches_rules" class="ws-filter-badge">规则过滤</span>
                    <span class="ws-row-title" :title="item.title">{{ item.title }}</span>
                  </div>

                  <div class="ws-row-meta">
                    <div class="ws-cell ws-cell--group" :title="item.subtitle_group || '未知字幕组'">
                      {{ item.subtitle_group || '未知字幕组' }}
                    </div>
                    <div class="ws-cell ws-cell--size">{{ formatSize(item.file_size) }}</div>
                    <div class="ws-cell ws-cell--time">{{ formatPublishTime(item.published_at) }}</div>
                  </div>

                  <div class="ws-cell ws-cell--actions">
                    <el-tooltip v-if="item.magnet_url" content="复制磁力" placement="top" :trigger-keys="[]">
                      <button
                        type="button"
                        class="ws-row-btn"
                        aria-label="复制磁力"
                        @click="copyMagnet(item)"
                      >
                        <el-icon><DocumentCopy /></el-icon>
                      </button>
                    </el-tooltip>
                    <el-tooltip v-if="item.torrent_url" content="下载种子" placement="top" :trigger-keys="[]">
                      <button
                        type="button"
                        class="ws-row-btn"
                        aria-label="下载种子"
                        @click="downloadTorrent(item)"
                      >
                        <el-icon><Download /></el-icon>
                      </button>
                    </el-tooltip>
                    <span v-if="!item.magnet_url && !item.torrent_url" class="ws-no-link">无下载</span>
                  </div>
                </div>
              </div>

              <div v-if="loadingMore" class="ws-load-more-skeleton" aria-label="正在加载更多">
                <span class="ws-skeleton__title"></span>
                <span class="ws-skeleton__meta"></span>
              </div>

              <div v-if="loadMoreError" class="ws-load-more-error" role="alert">
                <span>{{ loadMoreError }}</span>
                <button type="button" class="ws-state__btn" :disabled="loadingMore" @click="loadMore">
                  重试
                </button>
              </div>

              <div class="ws-list-footer">
                <button
                  v-if="showLoadMore"
                  type="button"
                  class="ws-load-more-btn"
                  :disabled="loadingMore"
                  :aria-busy="loadingMore"
                  @click="loadMore"
                >
                  <el-icon v-if="loadingMore" class="is-loading" aria-hidden="true"><Loading /></el-icon>
                  <span>{{ loadingMore ? '加载中…' : '加载更多' }}</span>
                </button>
                <router-link
                  v-if="limitReached"
                  class="ws-detail-link ws-detail-link--primary"
                  :to="`/bangumi/${subscription.bangumi.id}`"
                >
                  在番剧详情查看全部
                  <el-icon aria-hidden="true"><ArrowRight /></el-icon>
                </router-link>
                <router-link
                  class="ws-detail-link"
                  :to="`/bangumi/${subscription.bangumi.id}`"
                >
                  查看更多剧集
                  <el-icon aria-hidden="true"><ArrowRight /></el-icon>
                </router-link>
              </div>
            </template>
          </div>
        </div>
      </div>

      <div v-if="mobile" class="ws-danger ws-danger--mobile">
        <button
          type="button"
          class="ws-danger-link"
          :disabled="deletePending || statusPending"
          :aria-busy="deletePending"
          @click="handleUnsubscribe"
        >
          <el-icon aria-hidden="true"><Delete /></el-icon>
          <span>{{ deletePending ? '取消中…' : '取消订阅' }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import axios from 'axios'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bangumiApi, subscriptionApi } from '@/api'
import FilterRuleSummary from '@/components/FilterRuleSummary.vue'
import type {
  FilterRuleFields,
  Subscription,
  SubscriptionEpisodeItem,
  SubscriptionEpisodesResponse,
  SubscriptionGroup,
  SubscriptionSubtitleGroupFacet,
} from '@/types'
import { grayState } from '@/utils/bangumi'
import { ruleHasConditions } from '@/utils/filter'
import { formatBeijingTime } from '@/utils/time'

const PAGE_SIZE = 10
const MAX_LOADED_ITEMS = 50

const props = defineProps<{
  subscription: Subscription
  group: SubscriptionGroup | null
  mobile: boolean
  refreshToken: number
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'edit-rules'): void
  (e: 'updated', subscription: Subscription): void
  (e: 'unsubscribed', subscription: Subscription): void
  (e: 'confirm-visibility', visible: boolean): void
}>()

const scope = ref<'matched' | 'all'>('matched')
const selectedSubtitleGroup = ref('')
const items = ref<SubscriptionEpisodeItem[]>([])
const matchedTotal = ref(0)
const allTotal = ref(0)
const total = ref(0)
const facets = ref<SubscriptionSubtitleGroupFacet[]>([])
const page = ref(1)
const hasMore = ref(false)
const tableLoading = ref(true)
const loadingMore = ref(false)
const listError = ref('')
const loadMoreError = ref('')
const copyError = ref('')
const refreshLoading = ref(false)
const refreshError = ref('')
const status = ref(props.subscription.status)
const statusPending = ref(false)
const deletePending = ref(false)

let requestSeq = 0
let controller: AbortController | null = null

const groupName = computed(
  () => props.group?.name || props.subscription.group.name || '未分组',
)

const groupPaused = computed(() => {
  if (props.group) return props.group.status === 0
  return props.subscription.group.status === 0
})

const activeRuleMode = computed<'inherit' | 'custom'>(() =>
  props.subscription.filter_mode === 'custom' ? 'custom' : 'inherit',
)

const groupRule = computed<FilterRuleFields | null>(() => props.group)

const activeRule = computed<FilterRuleFields | null>(() =>
  activeRuleMode.value === 'custom' ? props.subscription.filter : groupRule.value,
)

const ruleSourceLabel = computed(() => {
  if (!ruleHasConditions(activeRule.value)) return '不过滤'
  return activeRuleMode.value === 'custom' ? '自定义过滤' : '继承组规则'
})

const staleCustomRule = computed(
  () =>
    activeRuleMode.value === 'inherit' &&
    ruleHasConditions(props.subscription.filter),
)

const secondaryMeta = computed(() => {
  const bangumi = props.subscription.bangumi
  const gray = grayState(bangumi)
  if (gray) return gray.label
  if (bangumi.source_updated_at) {
    return `更新于 ${formatBeijingTime(bangumi.source_updated_at)}`
  }
  if (bangumi.update_time && bangumi.update_time !== 'Unknown') {
    return `更新 ${bangumi.update_time}`
  }
  return ''
})

const editRulesButtonId = computed(() => `subscription-edit-rules-${props.subscription.id}`)
const episodesPanelId = computed(() => `subscription-episodes-panel-${props.subscription.id}`)
const scopeTabId = (value: 'matched' | 'all') => `subscription-scope-${value}-${props.subscription.id}`

const allGroupsCount = computed(() => (scope.value === 'matched' ? matchedTotal.value : allTotal.value))
const limitReached = computed(() => items.value.length >= MAX_LOADED_ITEMS)
const showLoadMore = computed(() => hasMore.value && !limitReached.value)
const matchedEmpty = computed(
  () => scope.value === 'matched' && matchedTotal.value === 0 && allTotal.value > 0,
)
const localEmpty = computed(() => allTotal.value === 0)
const emptySubtitleGroup = computed(
  () =>
    !localEmpty.value &&
    !matchedEmpty.value &&
    total.value === 0 &&
    selectedSubtitleGroup.value !== '',
)

function facetCount(facet: SubscriptionSubtitleGroupFacet): number {
  return scope.value === 'matched' ? facet.matched_count : facet.total_count
}

function formatPublishTime(value: string | null | undefined): string {
  if (!value) return '—'
  return formatBeijingTime(value)
}

function formatSize(size: number | null | undefined): string {
  if (size == null || !Number.isFinite(size) || size <= 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = size
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

function isCancelError(error: unknown): boolean {
  return axios.isCancel(error) || (error as { code?: string } | null)?.code === 'ERR_CANCELED'
}

function applyResponse(data: SubscriptionEpisodesResponse, append: boolean) {
  matchedTotal.value = data.matched_total
  allTotal.value = data.all_total
  total.value = data.total
  facets.value = data.subtitle_groups || []
  hasMore.value = data.has_more
  page.value = data.page
  if (append) {
    const seen = new Set(items.value.map(item => item.id))
    const merged = [...items.value]
    for (const item of data.items) {
      if (seen.has(item.id)) continue
      seen.add(item.id)
      merged.push(item)
    }
    items.value = merged.slice(0, MAX_LOADED_ITEMS)
    if (merged.length >= MAX_LOADED_ITEMS) hasMore.value = false
  } else {
    items.value = data.items
  }
}

async function fetchEpisodes(options: { append?: boolean; silent?: boolean } = {}) {
  const append = options.append === true
  const silent = options.silent === true
  const targetPage = append ? page.value + 1 : 1

  if (!append) {
    controller?.abort()
    controller = new AbortController()
  }
  const mySeq = ++requestSeq
  const signal = controller?.signal

  if (append) {
    loadingMore.value = true
    loadMoreError.value = ''
  } else {
    listError.value = ''
    loadMoreError.value = ''
    if (!silent) tableLoading.value = true
  }

  try {
    const response = await subscriptionApi.episodes(props.subscription.id, {
      scope: scope.value,
      subtitle_group: selectedSubtitleGroup.value || undefined,
      page: targetPage,
      page_size: PAGE_SIZE,
      signal,
    })
    if (mySeq !== requestSeq) return
    const data = response.data

    // 当前字幕组已不存在（例如规则刷新后本地剧集变化）：回到全部字幕组并重新拉取。
    if (
      selectedSubtitleGroup.value &&
      !(data.subtitle_groups || []).some(
        facet => facet.subtitle_group === selectedSubtitleGroup.value,
      )
    ) {
      selectedSubtitleGroup.value = ''
      void fetchEpisodes({ silent: silent || append })
      return
    }

    applyResponse(data, append)
  } catch (error) {
    if (isCancelError(error) || mySeq !== requestSeq) return
    if (append) {
      loadMoreError.value = '加载更多失败，请重试'
    } else {
      listError.value = '剧集列表加载失败'
    }
  } finally {
    if (mySeq === requestSeq) {
      tableLoading.value = false
      loadingMore.value = false
    }
  }
}

function selectScope(next: 'matched' | 'all') {
  if (scope.value === next) return
  scope.value = next
  page.value = 1
  hasMore.value = false
  void fetchEpisodes()
}

function selectSubtitleGroup(name: string) {
  if (selectedSubtitleGroup.value === name) return
  selectedSubtitleGroup.value = name
  page.value = 1
  hasMore.value = false
  void fetchEpisodes()
}

function viewAllEpisodes() {
  if (selectedSubtitleGroup.value) {
    const facet = facets.value.find(item => item.subtitle_group === selectedSubtitleGroup.value)
    if (!facet || facet.total_count === 0) selectedSubtitleGroup.value = ''
  }
  scope.value = 'all'
  page.value = 1
  hasMore.value = false
  void fetchEpisodes()
}

async function loadMore() {
  if (loadingMore.value || !showLoadMore.value || limitReached.value) return
  await fetchEpisodes({ append: true })
}

async function handleRefreshEpisodes() {
  if (refreshLoading.value) return
  refreshLoading.value = true
  refreshError.value = ''
  try {
    await bangumiApi.refreshEpisodes(props.subscription.bangumi.id)
    ElMessage.success('剧集已刷新')
    await fetchEpisodes()
  } catch {
    refreshError.value = '刷新剧集失败，请重试'
  } finally {
    refreshLoading.value = false
  }
}

async function handleStatusChange(value: string | number | boolean) {
  if (statusPending.value || deletePending.value) return
  const nextStatus = value ? 1 : 0
  const previousStatus = status.value
  status.value = nextStatus
  statusPending.value = true
  try {
    const response = await subscriptionApi.update(props.subscription.id, { status: nextStatus })
    const updated = response.data as Subscription
    status.value = updated?.status ?? nextStatus
    emit('updated', updated)
    ElMessage.success(nextStatus === 1 ? '订阅已启用' : '订阅已暂停')
  } catch {
    status.value = previousStatus
  } finally {
    statusPending.value = false
  }
}

async function handleUnsubscribe() {
  if (deletePending.value || statusPending.value) return
  emit('confirm-visibility', true)
  try {
    await ElMessageBox.confirm(
      `确定取消订阅「${props.subscription.bangumi.name}」？`,
      '取消订阅',
      {
        type: 'warning',
        confirmButtonText: '取消订阅',
        cancelButtonText: '保留',
      },
    )
  } catch {
    return
  } finally {
    emit('confirm-visibility', false)
  }

  deletePending.value = true
  try {
    await subscriptionApi.delete(props.subscription.id)
    ElMessage.success('取消订阅成功')
    emit('unsubscribed', props.subscription)
  } catch {
    // Error handled by interceptor; keep card and workspace.
  } finally {
    deletePending.value = false
  }
}

async function copyMagnet(item: SubscriptionEpisodeItem) {
  if (!item.magnet_url) return
  copyError.value = ''
  try {
    if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable')
    await navigator.clipboard.writeText(item.magnet_url)
    ElMessage.success('磁力链接已复制到剪贴板')
  } catch {
    copyError.value = '复制失败，请手动复制磁力链接'
    ElMessage.error(copyError.value)
  }
}

function downloadTorrent(item: SubscriptionEpisodeItem) {
  if (!item.torrent_url) return
  window.open(item.torrent_url, '_blank', 'noopener')
}

watch(
  () => props.subscription.status,
  (value) => {
    if (!statusPending.value) status.value = value
  },
)

watch(
  () => props.refreshToken,
  () => {
    // 规则/订阅设置保存后静默重拉摘要与当前列表，保持当前 tab、字幕组与滚动位置。
    void fetchEpisodes({ silent: true })
  },
)

onMounted(() => {
  void fetchEpisodes()
})

onBeforeUnmount(() => {
  requestSeq += 1
  controller?.abort()
  controller = null
})
</script>

<style scoped lang="scss">
.ws {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  color: var(--el-text-color-primary);
  background: #fff;
}

.ws-header {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
  padding: 14px 16px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.ws-header--mobile {
  align-items: center;
  padding: 10px 12px;
  background: #fff;
}

.ws-header__text {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.ws-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  min-width: 0;
}

.ws-title {
  display: inline-flex;
  align-items: flex-start;
  gap: 4px;
  min-width: 0;
  max-width: 100%;
  color: var(--el-text-color-primary);
  font-size: 16px;
  font-weight: 600;
  line-height: 1.35;
  text-decoration: none;
  overflow-wrap: anywhere;

  &:hover {
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
    border-radius: 4px;
  }
}

.ws-title__text {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  min-width: 0;
  word-break: break-word;
}

.ws-title__icon {
  flex: 0 0 auto;
  margin-top: 3px;
  color: var(--el-text-color-placeholder);
  font-size: 13px;
}

.ws-group-chip {
  display: inline-flex;
  align-items: center;
  max-width: 200px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 999px;
  background: var(--el-fill-color-lighter);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-status-text {
  color: var(--el-color-primary-dark-2);
  font-size: 12px;
  line-height: 1.4;
  white-space: nowrap;

  &--paused {
    color: var(--el-text-color-secondary);
  }
}

.ws-submeta {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.ws-collapse-btn {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
  transition: background 0.18s, color 0.18s, border-color 0.18s;

  &:hover {
    border-color: var(--el-border-color-lighter);
    background: var(--el-fill-color-light);
    color: var(--el-text-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }

  &--back {
    width: 44px;
    height: 44px;
    margin-left: -4px;
  }
}

.ws-scroll {
  min-width: 0;
}

.ws-scroll--mobile {
  flex: 1 1 auto;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}

.ws-rulebar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 10px 20px;
  min-width: 0;
  padding: 12px 16px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: #fafbfc;
}

.ws-status-control {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  font-size: 13px;
}

.ws-label {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  white-space: nowrap;
}

.ws-status-value {
  color: var(--el-color-primary-dark-2);
  font-size: 12px;
  white-space: nowrap;

  &--paused {
    color: var(--el-text-color-secondary);
  }
}

.ws-group-paused {
  display: inline-flex;
  flex: 1 1 100%;
  align-items: center;
  gap: 5px;
  order: 3;
  margin: 0;
  color: var(--el-color-warning-dark-2);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.ws-rule-info {
  display: flex;
  flex: 1 1 360px;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.ws-rule-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  min-width: 0;
}

.ws-rule-source {
  color: var(--el-text-color-regular);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.ws-stale-hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.ws-edit-btn {
  height: 36px;
  margin-left: auto;
  padding: 0 12px;
  border-color: var(--el-color-primary-light-7);
  border-radius: 8px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2);
  font-size: 13px;

  &:hover:not(:disabled) {
    border-color: var(--el-color-primary-light-5);
    background: var(--el-color-primary-light-8);
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }
}

.ws-body {
  display: grid;
  grid-template-columns: 216px minmax(0, 1fr);
  align-items: stretch;
  gap: 16px;
  min-width: 0;
  padding: 14px 16px 16px;
}

.ws-groups {
  display: flex;
  flex-direction: column;
  height: 0;
  min-width: 0;
  min-height: 100%;
}

.ws-group-list {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  padding-right: 2px;
}

.ws-group-item {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: 36px;
  padding: 6px 8px 6px 10px;
  border: 1px solid transparent;
  border-left: 2px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.35;
  text-align: left;
  cursor: pointer;
  transition: background 0.16s, color 0.16s, border-color 0.16s;

  &:hover {
    background: var(--el-fill-color-light);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: -1px;
  }

  &.active {
    border-color: transparent;
    border-left-color: var(--el-color-primary);
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary-dark-2);
    font-weight: 600;
  }
}

.ws-group-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-group-count {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.ws-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.ws-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
  margin-bottom: 8px;
}

.ws-tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}

.ws-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-secondary);
  font-family: inherit;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  transition: background 0.16s, color 0.16s, box-shadow 0.16s;

  &:hover {
    color: var(--el-text-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 1px;
  }

  &.active {
    background: #fff;
    color: var(--el-color-primary-dark-2);
    font-weight: 600;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
  }
}

.ws-tab-count {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.ws-total {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  white-space: nowrap;
}

.ws-list {
  min-width: 0;
}

.ws-inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
  padding: 8px 10px;
  border: 1px solid var(--el-color-danger-light-7);
  border-radius: 8px;
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
  font-size: 12px;
  line-height: 1.5;
}

.ws-inline-error__close {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}

.ws-table-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 120px 84px 140px 84px;
  align-items: center;
  gap: 12px;
  padding: 0 10px 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.4;
}

.ws-head--actions {
  text-align: right;
}

.ws-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 120px 84px 140px 84px;
  align-items: center;
  gap: 12px;
  min-width: 0;
  padding: 8px 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  transition: background 0.16s;

  &:hover {
    background: var(--el-fill-color-lighter);
  }

  &--filtered {
    .ws-row-title,
    .ws-cell--group,
    .ws-cell--size,
    .ws-cell--time {
      color: var(--el-text-color-secondary);
    }

    .ws-row-btn {
      opacity: 0.78;
    }
  }
}

.ws-cell {
  min-width: 0;
  font-size: 12px;
  line-height: 1.5;
}

.ws-cell--title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  min-width: 0;
}

.ws-row-title {
  display: -webkit-box;
  flex: 1 1 auto;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  min-width: 0;
  color: var(--el-text-color-primary);
  font-size: 13px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.ws-filter-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 999px;
  background: var(--el-fill-color-lighter);
  color: var(--el-text-color-secondary);
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

.ws-cell--group {
  overflow: hidden;
  color: var(--el-text-color-regular);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-cell--size,
.ws-cell--time {
  color: var(--el-text-color-secondary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ws-row-meta {
  display: contents;
}

.ws-cell--actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

.ws-row-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--el-text-color-regular);
  cursor: pointer;
  transition: background 0.16s, color 0.16s, border-color 0.16s;

  &:hover {
    border-color: var(--el-color-primary-light-7);
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 1px;
  }
}

.ws-no-link {
  color: var(--el-text-color-placeholder);
  font-size: 12px;
  white-space: nowrap;
}

.ws-list-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px 16px;
  padding: 14px 8px 2px;
}

.ws-load-more-btn,
.ws-state__btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 34px;
  padding: 0 14px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: #fff;
  color: var(--el-text-color-regular);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.2;
  cursor: pointer;
  transition: background 0.16s, border-color 0.16s, color 0.16s;

  &:hover:not(:disabled) {
    border-color: var(--el-color-primary-light-5);
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary-dark-2);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.65;
  }

  &--primary {
    border-color: var(--el-color-primary-light-5);
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary-dark-2);
  }
}

.ws-detail-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.4;
  text-decoration: none;

  &:hover {
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary-light-5);
    outline-offset: 2px;
    border-radius: 4px;
  }

  &--primary {
    color: var(--el-color-primary);
    font-weight: 600;
  }
}

.ws-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 220px;
  padding: 24px 16px;
  border: 1px dashed var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
  text-align: center;
}

.ws-state__icon {
  color: var(--el-text-color-placeholder);
  font-size: 26px;
}

.ws-state__title {
  margin: 0;
  color: var(--el-text-color-regular);
  font-size: 14px;
  font-weight: 600;
}

.ws-state__desc {
  max-width: 420px;
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.ws-state__error {
  margin: 0;
  color: var(--el-color-danger);
  font-size: 12px;
  line-height: 1.5;
}

.ws-skeleton {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 4px;
}

.ws-skeleton__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 110px 100px 76px;
  align-items: center;
  gap: 12px;
  padding: 12px 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.ws-skeleton__title,
.ws-skeleton__meta,
.ws-skeleton__action {
  display: block;
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, #eef0f3 25%, #f6f7f9 37%, #eef0f3 63%);
  background-size: 400% 100%;
  animation: ws-shimmer 1.4s ease infinite;
}

.ws-skeleton__meta--short {
  width: 64%;
}

.ws-skeleton__action {
  width: 32px;
  height: 32px;
  justify-self: end;
  border-radius: 7px;
}

.ws-load-more-skeleton {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 110px;
  gap: 12px;
  padding: 12px 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.ws-load-more-error {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 10px 0 0;
  color: var(--el-color-danger);
  font-size: 12px;
}

.ws-danger {
  flex: 0 0 auto;
  border-top: 1px solid var(--el-border-color-lighter);
}

.ws-danger--desktop {
  margin-top: 12px;
  padding-top: 12px;
}

.ws-danger--mobile {
  margin-top: 12px;
  padding: 12px 16px 20px;
}

.ws-danger-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 32px;
  padding: 0 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-color-danger);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.2;
  cursor: pointer;
  transition: background 0.16s, color 0.16s;

  &:hover:not(:disabled) {
    background: var(--el-color-danger-light-9);
    color: var(--el-color-danger-dark-2);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-danger-light-5);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.6;
  }
}

@keyframes ws-shimmer {
  0% {
    background-position: 100% 50%;
  }

  100% {
    background-position: 0 50%;
  }
}

/* 1024–1279 的卡片列数较少，工作区实际宽度有限：隐藏次要“大小”列并收窄左栏。 */
@media (min-width: 768px) and (max-width: 1279px) {
  .ws-table-head,
  .ws-row {
    grid-template-columns: minmax(0, 1fr) 104px 118px 72px;
    gap: 8px;
  }

  .ws-head--size,
  .ws-cell--size {
    display: none;
  }

  .ws-body {
    grid-template-columns: 160px minmax(0, 1fr);
    gap: 10px;
    padding: 10px;
  }

  .ws-rulebar {
    padding: 10px 12px;
  }
}

/* 768–1023 进一步改为两行卡片，保证标题、字幕组、时间与操作始终可读。 */
@media (min-width: 768px) and (max-width: 1023px) {
  .ws-table-head {
    display: none;
  }

  .ws-row {
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas:
      'title title'
      'meta actions';
    align-items: start;
    gap: 6px 10px;
    padding: 10px 8px;
  }

  .ws-cell--title {
    grid-area: title;
    align-items: flex-start;
  }

  .ws-row-meta {
    display: flex;
    grid-area: meta;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    min-width: 0;
  }

  .ws-cell--actions {
    grid-area: actions;
    align-self: end;
  }
}

@media (max-width: 767px) {
  .ws-header {
    padding: 10px 12px;
  }

  .ws-title {
    flex: 1 1 100%;
    font-size: 15px;
  }

  .ws-title-row {
    gap: 4px 8px;
  }

  .ws-group-chip {
    max-width: 160px;
  }

  .ws-rulebar {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
    padding: 12px;
  }

  .ws-status-control {
    min-height: 44px;

    :deep(.el-switch) {
      min-height: 44px;
    }
  }

  .ws-group-paused {
    order: 0;
  }

  .ws-rule-info {
    flex: 0 0 auto;
  }

  .ws-rule-heading {
    align-items: flex-start;
  }

  .ws-edit-btn {
    flex: 1 1 100%;
    width: 100%;
    height: 44px;
    margin-left: 0;
  }

  .ws-body {
    display: block;
    padding: 12px;
  }

  .ws-groups {
    display: block;
    height: auto;
    min-height: 0;
    margin-bottom: 12px;
  }

  .ws-group-list {
    flex-direction: row;
    gap: 8px;
    overflow-x: auto;
    overflow-y: hidden;
    padding: 0 0 4px;
  }

  .ws-group-item {
    width: auto;
    min-height: 44px;
    padding: 0 12px;
    border: 1px solid var(--el-border-color-lighter);
    border-left-width: 1px;
    border-radius: 999px;
    background: #fff;
    white-space: nowrap;

    &.active {
      border-color: var(--el-color-primary-light-5);
      background: var(--el-color-primary-light-9);
      box-shadow: inset 2px 0 0 var(--el-color-primary);
    }
  }

  .ws-group-name {
    max-width: 150px;
  }

  .ws-list-head {
    flex-wrap: wrap;
    gap: 8px;
  }

  .ws-tab {
    min-height: 44px;
    padding: 0 12px;
  }

  .ws-table-head {
    display: none;
  }

  .ws-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas:
      'title title'
      'meta actions';
    align-items: start;
    gap: 6px 10px;
    padding: 12px 4px;
  }

  .ws-cell--title {
    grid-area: title;
    align-items: flex-start;
  }

  .ws-row-meta {
    display: flex;
    grid-area: meta;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    min-width: 0;
  }

  .ws-cell--size {
    display: block;
  }

  .ws-cell--group {
    max-width: 100%;
  }

  .ws-cell--actions {
    grid-area: actions;
    align-self: end;
    gap: 6px;
  }

  .ws-row-btn {
    width: 44px;
    height: 44px;
  }

  .ws-load-more-btn,
  .ws-state__btn {
    min-height: 44px;
  }

  .ws-detail-link {
    min-height: 44px;
    padding: 0 6px;
  }

  .ws-danger-link {
    min-height: 44px;
    padding: 0 8px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ws-skeleton__title,
  .ws-skeleton__meta,
  .ws-skeleton__action {
    animation: none;
  }

  .ws-collapse-btn,
  .ws-group-item,
  .ws-tab,
  .ws-row,
  .ws-row-btn,
  .ws-load-more-btn,
  .ws-state__btn,
  .ws-danger-link,
  .ws-edit-btn {
    transition: none !important;
  }
}
</style>
