<template>
  <div ref="pageRef" class="page-container calendar-page" :style="pageStyle">
    <h1 class="sr-only">番剧日历</h1>

    <div ref="toolbarRef" class="calendar-toolbar">
      <nav
        v-if="showQuickNav"
        class="calendar-toolbar__nav"
        aria-label="快速跳转到分组"
      >
        <div ref="quickNavScrollerRef" class="quick-nav__scroller">
          <button
            v-for="item in quickNavItems"
            :key="item.key"
            type="button"
            class="quick-nav__item"
            :class="{ 'is-active': activeKey === item.key }"
            :data-key="item.key"
            :aria-label="`${item.label} · ${item.count} 部番剧`"
            :aria-current="activeKey === item.key ? 'true' : undefined"
            :aria-controls="sectionId(item.key)"
            @click="handleNavClick(item)"
          >
            <span class="quick-nav__label">{{ item.label }}</span>
            <span class="quick-nav__count">· {{ item.count }}</span>
          </button>
        </div>
      </nav>
      <div v-else class="calendar-toolbar__nav calendar-toolbar__nav--empty" aria-hidden="true"></div>

      <span class="calendar-toolbar__divider" aria-hidden="true"></span>

      <div class="calendar-toolbar__controls">
        <el-select
          v-if="hasMultipleDataSources"
          v-model="dataSource"
          size="small"
          aria-label="数据源"
          class="calendar-toolbar__source calendar-toolbar__source--multi"
          @change="handleDataSourceChange"
        >
          <el-option
            v-for="source in availableDataSources"
            :key="source.value"
            :label="source.label"
            :value="source.value"
          />
        </el-select>
        <span
          v-else
          class="calendar-toolbar__source calendar-toolbar__source--single"
          aria-label="数据源：蜜柑"
        >
          {{ singleDataSourceLabel }}
        </span>

        <el-tooltip
          v-if="userStore.isAdmin"
          :content="refreshActionLabel"
          placement="bottom"
          :show-after="300"
        >
          <span class="calendar-toolbar__refresh-anchor">
            <button
              type="button"
              class="calendar-toolbar__refresh"
              :class="{ 'is-refreshing': refreshing }"
              :disabled="refreshing"
              :aria-label="refreshActionLabel"
              :aria-busy="refreshing ? 'true' : undefined"
              @click="refreshCalendar"
            >
              <el-icon aria-hidden="true"><Refresh /></el-icon>
            </button>
          </span>
        </el-tooltip>

        <div class="calendar-toolbar__season">
          <SeasonPicker
            :model-value="currentSelection"
            :disabled="refreshing"
            @select="handleSeasonSelect"
          />
        </div>
      </div>
    </div>

    <div class="calendar-content">
      <el-skeleton v-if="loading" class="calendar-skeleton" :rows="10" animated />

      <div v-else-if="loadError" class="calendar-state calendar-state--error" role="alert">
        <el-result icon="error" title="加载失败" sub-title="番剧日历加载失败，请重试">
          <template #extra>
            <el-button type="primary" @click="fetchCalendar">重试</el-button>
          </template>
        </el-result>
      </div>

      <template v-else-if="displayDays.length">
        <section
          v-for="day in displayDays"
          :id="sectionId(normalizeWeekdayKey(day.weekday))"
          :key="normalizeWeekdayKey(day.weekday)"
          :data-weekday-key="normalizeWeekdayKey(day.weekday)"
          class="weekday-section"
          :aria-labelledby="`${sectionId(normalizeWeekdayKey(day.weekday))}-title`"
        >
          <div class="weekday-header">
            <h3 :id="`${sectionId(normalizeWeekdayKey(day.weekday))}-title`" class="weekday-title">
              <span>{{ weekdayLabel(day.weekday) }}</span>
              <span v-if="isToday(day.weekday)" class="weekday-title__today">今天</span>
            </h3>
            <span class="weekday-count">{{ day.bangumi_list.length }} 部</span>
          </div>

          <div class="card-grid">
            <el-card
              v-for="bangumi in day.bangumi_list"
              :key="bangumi.id"
              shadow="never"
              :class="['bangumi-card', { 'bangumi-card--gray': isGrayCard(bangumi) }]"
              @click="openBangumi(bangumi)"
            >
              <div class="calendar-card__cover" :title="grayStatusTitle(bangumi) || undefined">
                <img
                  :src="coverThumb(bangumi.cover, 320)"
                  :srcset="coverSrcset(bangumi.cover)"
                  :alt="bangumi.name"
                  class="calendar-card__cover-image"
                  loading="lazy"
                  @error="onImgError"
                />
                <span
                  v-if="typeBadgeLabel(bangumi.update_time)"
                  class="calendar-card__type"
                >
                  {{ typeBadgeLabel(bangumi.update_time) }}
                </span>
              </div>
              <div class="calendar-card__body">
                <div class="calendar-card__title" :title="bangumi.name">{{ bangumi.name }}</div>
                <div class="calendar-card__meta">
                  <span v-if="bangumi.is_subscribed" class="calendar-card__subscribed">已订阅</span>
                  <span
                    v-if="hasNoResources(bangumi)"
                    class="calendar-card__gray-state"
                    :title="grayStatusTitle(bangumi)"
                    :aria-label="grayStatusTitle(bangumi)"
                  >
                    暂无资源
                  </span>
                  <SeasonTags
                    v-if="bangumi.seasons && bangumi.seasons.length"
                    :seasons="bangumi.seasons"
                  />
                  <span
                    v-if="updateTimeShort(bangumi)"
                    class="calendar-card__updated"
                    :title="updateTimeTitle(bangumi)"
                    :aria-label="updateTimeTitle(bangumi)"
                  >
                    {{ updateTimeShort(bangumi) }}
                  </span>
                </div>
              </div>
            </el-card>
          </div>
        </section>
      </template>

      <div v-else class="calendar-state calendar-state--empty">
        <el-empty description="该季度暂无番剧数据" :image-size="120" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { bangumiApi } from '@/api'
import SeasonPicker from '@/components/SeasonPicker.vue'
import SeasonTags from '@/components/SeasonTags.vue'
import { useUserStore } from '@/stores/user'
import { coverSrcset, coverThumb } from '@/utils/cover'
import { grayState, typeBadgeLabel } from '@/utils/bangumi'
import { formatBeijingTime } from '@/utils/time'
import {
  buildCalendarYearOptions,
  calendarQueryForSelection,
  isAnimeSeason,
  isArrivedSeason,
  resolveCalendarSelection,
  type AnimeSeason,
  type SeasonSelection,
} from '@/utils/season'

interface BangumiItem {
  id: number
  name: string
  cover: string
  update_time: string
  is_subscribed: boolean
  seasons: string[]
  start_date?: string | null
  source_updated_at?: string | null
  is_gray?: boolean | null
  is_unaired?: boolean
}

interface CalendarDay {
  weekday: string
  bangumi_list: BangumiItem[]
}

interface QuickNavItem {
  key: string
  label: string
  count: number
}

interface DataSourceOption {
  value: string
  label: string
}

// 当前前端只登记蜜柑一个可用源；多源时工具条自动切为紧凑选择器。
const availableDataSources: DataSourceOption[] = [
  { value: 'mikan', label: '蜜柑' },
]

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const loading = ref(false)
const loadError = ref(false)
const refreshing = ref(false)
const dataSource = ref('mikan')
const calendarData = ref<CalendarDay[]>([])

const pageRef = ref<HTMLElement | null>(null)
const toolbarRef = ref<HTMLElement | null>(null)
const quickNavScrollerRef = ref<HTMLElement | null>(null)
const toolbarHeight = ref(0)
const activeKey = ref('')

const initialSelection = resolveCalendarSelection(route.query.year, route.query.season)
const year = ref(initialSelection.year)
const season = ref<AnimeSeason>(initialSelection.season)
const currentSelection = computed<SeasonSelection>(() => ({ year: year.value, season: season.value }))
const hasMultipleDataSources = computed(() => availableDataSources.length > 1)
const singleDataSourceLabel = computed(() => availableDataSources[0]?.label || '蜜柑')
const refreshActionLabel = computed(() => (refreshing.value ? '正在刷新当前季度' : '刷新当前季度'))

// 与后端 current_anime_season 一致：统一按北京时间 Asia/Shanghai 计算星期，
// 避免浏览器所在时区或 UTC 月初 8 小时错位。
function getShanghaiWeekday(date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai',
    weekday: 'short',
  }).formatToParts(date)
  const values: Record<string, string> = {}
  for (const part of parts) {
    if (part.type !== 'literal') values[part.type] = part.value
  }
  return (values.weekday || '').toLowerCase()
}

const weekdayNames: Record<string, string> = {
  sun: '星期日',
  mon: '星期一',
  tue: '星期二',
  wed: '星期三',
  thu: '星期四',
  fri: '星期五',
  sat: '星期六',
  movie: '剧场版',
  ova: 'OVA',
  web: 'WEB',
  unknown: '未知',
}

// 以周一为一周基准顺序，便于按「今天」轮转
const weekdayOrder = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
// 非星期分组（剧场版/OVA/WEB/未知）统一排在星期分组之后
const specialDayOrder = ['movie', 'ova', 'web', 'unknown']

function normalizeWeekdayKey(weekday: string | null | undefined): string {
  return (weekday || 'unknown').trim().toLowerCase() || 'unknown'
}

function weekdayLabel(weekday: string): string {
  return weekdayNames[normalizeWeekdayKey(weekday)] || weekday || '未知'
}

function sectionId(key: string): string {
  return `calendar-section-${key}`
}

function todayWeekdayKey(): string {
  return getShanghaiWeekday()
}

function isToday(weekday: string): boolean {
  return normalizeWeekdayKey(weekday) === todayWeekdayKey()
}

// 灰色卡片：区分“未开播”和“已开播 · 暂无资源”；旧数据 is_gray=null 不误判、不加 class。
function isGrayCard(bangumi: BangumiItem): boolean {
  return grayState(bangumi) !== null
}

function grayStatusTitle(bangumi: BangumiItem): string {
  return grayState(bangumi)?.label || ''
}

// 未开播仅用封面置灰表达（不显示可见标签）；已开播暂无资源统一显示精简文案“暂无资源”，
// 完整含义保留在 title/aria-label 与封面 title 中，避免挤压两行标题与季度摘要。
function hasNoResources(bangumi: BangumiItem): boolean {
  return grayState(bangumi)?.kind === 'no_resources'
}

// 使用卡片现有 source_updated_at（UTC），按北京时间显示，不二次偏移；无值不显示占位。
function updateTimeFull(bangumi: BangumiItem): string {
  if (!bangumi.source_updated_at) return ''
  const formatted = formatBeijingTime(bangumi.source_updated_at)
  return formatted && formatted !== '-' ? formatted : ''
}

function updateTimeShort(bangumi: BangumiItem): string {
  const full = updateTimeFull(bangumi)
  const date = full.slice(0, 10)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return ''
  return `${date.replace(/-/g, '/')}更新`
}

function updateTimeTitle(bangumi: BangumiItem): string {
  const full = updateTimeFull(bangumi)
  return full ? `最近更新（北京时间）：${full}` : ''
}

// 以「今天」为起点重排：今天在最前，其后按星期顺序轮转（今天之后的本周日期在前），
// 非星期分组固定放在最后，避免周日总是排在第一屏。
function sortFromToday(days: CalendarDay[]): CalendarDay[] {
  const startIndex = weekdayOrder.indexOf(todayWeekdayKey())
  const rankOf = (weekday: string): [number, number] => {
    const key = (weekday || '').toLowerCase()
    const index = weekdayOrder.indexOf(key)
    if (index !== -1) {
      return [0, (index - startIndex + weekdayOrder.length) % weekdayOrder.length]
    }
    const specialIndex = specialDayOrder.indexOf(key)
    return [1, specialIndex === -1 ? specialDayOrder.length : specialIndex]
  }

  return [...days].sort((a, b) => {
    const [groupA, rankA] = rankOf(a.weekday)
    const [groupB, rankB] = rankOf(b.weekday)
    return groupA - groupB || rankA - rankB
  })
}

function onImgError(e: Event) {
  const img = e.target as HTMLImageElement
  if (img.src.includes('/placeholder.png')) return
  // 清掉 srcset，否则浏览器可能继续加载失败的 2x 候选图
  img.removeAttribute('srcset')
  img.src = '/placeholder.png'
}

// 分组顺序沿用 sortFromToday 的结果，只为有数据的分组生成快捷导航与分组区块。
const displayDays = computed(() =>
  calendarData.value.filter((day) => Array.isArray(day.bangumi_list) && day.bangumi_list.length > 0),
)

const quickNavItems = computed<QuickNavItem[]>(() =>
  displayDays.value.map((day) => ({
    key: normalizeWeekdayKey(day.weekday),
    label: weekdayLabel(day.weekday),
    count: day.bangumi_list.length,
  })),
)

const showQuickNav = computed(
  () => !loading.value && !loadError.value && quickNavItems.value.length > 0,
)

const pageStyle = computed(() => ({
  '--calendar-toolbar-height': `${toolbarHeight.value || 56}px`,
}))

let calendarRequestId = 0
let calendarSelectionGeneration = 0
let isCalendarAlive = true

function isCurrentCalendarResult(
  requestId: number,
  generation: number,
  requestYear: number,
  requestSeason: AnimeSeason,
): boolean {
  return isCalendarAlive
    && requestId === calendarRequestId
    && generation === calendarSelectionGeneration
    && requestYear === year.value
    && requestSeason === season.value
}

// 应用滚动容器是 MainLayout 的 .main-content（不是 window）。
function findScrollRoot(): HTMLElement | null {
  return document.querySelector<HTMLElement>('.main-content')
}

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

let scrollRoot: HTMLElement | null = null
let scrollSpyFrame: number | null = null

function getSectionElements(): HTMLElement[] {
  const root = pageRef.value
  if (!root) return []
  return Array.from(root.querySelectorAll<HTMLElement>('.weekday-section[data-weekday-key]'))
}

function centerActiveChip(key: string) {
  const scroller = quickNavScrollerRef.value
  if (!scroller || scroller.scrollWidth <= scroller.clientWidth) return
  const button = Array.from(scroller.querySelectorAll<HTMLButtonElement>('.quick-nav__item'))
    .find((item) => item.dataset.key === key)
  if (!button) return
  const scrollerRect = scroller.getBoundingClientRect()
  const buttonRect = button.getBoundingClientRect()
  const maxScrollLeft = scroller.scrollWidth - scroller.clientWidth
  const targetLeft = Math.max(
    0,
    Math.min(
      scroller.scrollLeft + (buttonRect.left - scrollerRect.left) - (scrollerRect.width - buttonRect.width) / 2,
      maxScrollLeft,
    ),
  )
  scroller.scrollTo({
    left: targetLeft,
    behavior: prefersReducedMotion() ? 'auto' : 'smooth',
  })
}

function setActiveKey(key: string) {
  if (!key || activeKey.value === key) return
  activeKey.value = key
  void nextTick(() => centerActiveChip(key))
}

function computeActiveKeyFromScroll() {
  const container = scrollRoot
  const items = quickNavItems.value
  if (!container || items.length === 0) return
  const sections = getSectionElements()
  if (sections.length === 0) return

  const firstKey = sections[0]?.dataset.weekdayKey || items[0].key
  if (container.scrollTop <= 2) {
    setActiveKey(firstKey)
    return
  }

  const containerRect = container.getBoundingClientRect()
  const navOffset = (toolbarRef.value?.offsetHeight ?? toolbarHeight.value) + 18
  const threshold = containerRect.top + navOffset
  let nextKey = firstKey
  for (const section of sections) {
    const key = section.dataset.weekdayKey
    if (!key) continue
    if (section.getBoundingClientRect().top <= threshold) nextKey = key
    else break
  }

  // 末尾分组较短或页面滚到底时，末尾分组可能无法顶到吸顶栏下方，此时按当前位置兜底高亮末项。
  const maxScrollTop = Math.max(0, container.scrollHeight - container.clientHeight)
  const atBottom = maxScrollTop > 0 && container.scrollTop >= maxScrollTop - 0.5
  if (atBottom) {
    const lastKey = sections[sections.length - 1]?.dataset.weekdayKey
    if (lastKey) nextKey = lastKey
  }
  setActiveKey(nextKey)
}

function handleScroll() {
  if (scrollSpyFrame !== null) return
  scrollSpyFrame = requestAnimationFrame(() => {
    scrollSpyFrame = null
    computeActiveKeyFromScroll()
  })
}

function measureToolbarHeight() {
  const height = toolbarRef.value?.offsetHeight ?? 0
  if (toolbarHeight.value !== height) toolbarHeight.value = height
}

function handleResize() {
  measureToolbarHeight()
  void nextTick(() => {
    computeActiveKeyFromScroll()
    centerActiveChip(activeKey.value)
  })
}

function teardownQuickNav() {
  if (scrollRoot) {
    scrollRoot.removeEventListener('scroll', handleScroll)
    scrollRoot = null
  }
  window.removeEventListener('resize', handleResize)
  if (scrollSpyFrame !== null) {
    cancelAnimationFrame(scrollSpyFrame)
    scrollSpyFrame = null
  }
}

function bindQuickNav() {
  teardownQuickNav()
  const container = findScrollRoot()
  if (container) {
    scrollRoot = container
    container.addEventListener('scroll', handleScroll, { passive: true })
  }
  window.addEventListener('resize', handleResize, { passive: true })
  measureToolbarHeight()
  computeActiveKeyFromScroll()
}

async function resetAfterCalendarLoaded(
  requestId: number,
  generation: number,
  requestYear: number,
  requestSeason: AnimeSeason,
) {
  teardownQuickNav()
  await nextTick()
  // nextTick 期间可能已切到新季度、发起新请求或卸载离开日历页，避免旧结果重置/残留共享滚动监听。
  if (!isCurrentCalendarResult(requestId, generation, requestYear, requestSeason)) return

  const container = findScrollRoot()
  if (container) container.scrollTop = 0
  const scroller = quickNavScrollerRef.value
  if (scroller) scroller.scrollLeft = 0
  activeKey.value = quickNavItems.value[0]?.key ?? ''

  if (quickNavItems.value.length === 0) return
  bindQuickNav()
  void nextTick(() => centerActiveChip(activeKey.value))
}

function handleNavClick(item: QuickNavItem) {
  const container = scrollRoot ?? findScrollRoot()
  if (!container) return
  const section = document.getElementById(sectionId(item.key))
  if (!section) return

  // 先乐观高亮；点击当前项也要滚回目标顶部，因此不提前返回。
  setActiveKey(item.key)
  if (activeKey.value === item.key) centerActiveChip(item.key)

  const containerRect = container.getBoundingClientRect()
  const sectionRect = section.getBoundingClientRect()
  const navOffset = (toolbarRef.value?.offsetHeight ?? toolbarHeight.value) + 16
  const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight)
  const targetTop = Math.max(
    0,
    Math.min(
      container.scrollTop + sectionRect.top - containerRect.top - navOffset,
      maxScroll,
    ),
  )
  const reduceMotion = prefersReducedMotion()
  container.scrollTo({ top: targetTop, behavior: reduceMotion ? 'auto' : 'smooth' })
  if (reduceMotion) {
    computeActiveKeyFromScroll()
    requestAnimationFrame(() => computeActiveKeyFromScroll())
  }
}

async function fetchCalendar() {
  const requestId = ++calendarRequestId
  const generation = calendarSelectionGeneration
  const requestYear = year.value
  const requestSeason = season.value
  // 开始新请求时先停掉旧季度的滚动监听，避免旧导航继续响应。
  teardownQuickNav()
  loading.value = true
  loadError.value = false

  let succeeded = false
  try {
    const response = await bangumiApi.getCalendar(dataSource.value, requestYear, requestSeason)
    if (requestId !== calendarRequestId) return
    calendarData.value = sortFromToday(response.data ?? [])
    succeeded = true
  } catch {
    if (requestId !== calendarRequestId) return
    calendarData.value = []
    loadError.value = true
  } finally {
    if (requestId === calendarRequestId) loading.value = false
  }

  if (requestId !== calendarRequestId) return
  if (succeeded) {
    await resetAfterCalendarLoaded(requestId, generation, requestYear, requestSeason)
    return
  }

  // 失败时展示页内错误态，清空旧选择内容并回到顶部。
  activeKey.value = ''
  teardownQuickNav()
  await nextTick()
  if (!isCurrentCalendarResult(requestId, generation, requestYear, requestSeason)) return
  const container = findScrollRoot()
  if (container) container.scrollTop = 0
}

async function refreshCalendar() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    const response = await bangumiApi.refresh(dataSource.value, year.value, season.value)
    ElMessage.success(response.data?.message || '刷新成功')
    await fetchCalendar()
  } catch {
    // Error handled by interceptor
  } finally {
    refreshing.value = false
  }
}

function handleDataSourceChange() {
  void fetchCalendar()
}

function queryParamMatches(value: unknown, expected: string | undefined): boolean {
  if (expected === undefined) return value === undefined
  return typeof value === 'string' && value === expected
}

function calendarQueryMatches(selection: SeasonSelection): boolean {
  const target = calendarQueryForSelection(selection)
  return queryParamMatches(route.query.year, target.year)
    && queryParamMatches(route.query.season, target.season)
}

function buildCalendarQuery(selection: SeasonSelection): Record<string, string | string[]> {
  const query: Record<string, string | string[]> = {}
  for (const [key, value] of Object.entries(route.query)) {
    if (key === 'year' || key === 'season' || value == null) continue
    if (typeof value === 'string') {
      if (value !== '') query[key] = value
    } else if (Array.isArray(value)) {
      const filtered = value.filter((item): item is string => typeof item === 'string' && item !== '')
      if (filtered.length > 0) query[key] = filtered
    }
  }
  Object.assign(query, calendarQueryForSelection(selection))
  return query
}

async function navigateCalendarQuery(selection: SeasonSelection, mode: 'push' | 'replace') {
  if (calendarQueryMatches(selection)) return
  const location = { path: route.path, query: buildCalendarQuery(selection) }
  if (mode === 'replace') {
    await router.replace(location)
  } else {
    await router.push(location)
  }
}

function handleSeasonSelect(selection: SeasonSelection) {
  if (!buildCalendarYearOptions().includes(selection.year)) return
  if (!isAnimeSeason(selection.season) || !isArrivedSeason(selection)) return
  if (selection.year === year.value && selection.season === season.value) return
  // 只更新 URL，由 route query watcher 统一发起一次日历请求（避免 select + watcher 双请求）。
  void navigateCalendarQuery(selection, 'push')
}

function openBangumi(bangumi: BangumiItem) {
  void router.push({
    path: `/bangumi/${bangumi.id}`,
    query: calendarQueryForSelection({ year: year.value, season: season.value }),
  })
}

function syncSelectionFromRoute() {
  if (route.name !== 'Home') return
  const resolved = resolveCalendarSelection(route.query.year, route.query.season)
  const changed = resolved.year !== year.value || resolved.season !== season.value
  year.value = resolved.year
  season.value = resolved.season
  if (!calendarQueryMatches(resolved)) {
    void navigateCalendarQuery(resolved, 'replace')
  }
  if (changed) {
    calendarSelectionGeneration += 1
    void fetchCalendar()
  }
}

watch(
  () => [route.query.year, route.query.season],
  syncSelectionFromRoute,
)

onMounted(() => {
  if (!calendarQueryMatches(initialSelection)) {
    void navigateCalendarQuery(initialSelection, 'replace')
  }
  void fetchCalendar()
})

onBeforeUnmount(() => {
  isCalendarAlive = false
  calendarRequestId += 1
  calendarSelectionGeneration += 1
  teardownQuickNav()
})
</script>

<style scoped lang="scss">
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.calendar-page {
  --calendar-gutter: 16px;
  --calendar-content-max: 1680px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  padding: 0;
}

.calendar-toolbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  gap: 12px;
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 56px;
  min-height: 56px;
  padding: 0 max(var(--calendar-gutter), calc((100% - var(--calendar-content-max)) / 2));
  border-bottom: 1px solid rgba(218, 222, 230, 0.82);
  background: rgba(255, 255, 255, 0.96);
  -webkit-backdrop-filter: blur(10px);
  backdrop-filter: blur(10px);
}

.calendar-toolbar__nav {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  min-width: 0;
  min-height: 38px;
}

.calendar-toolbar__nav--empty {
  min-height: 38px;
}

.quick-nav__scroller {
  display: flex;
  align-items: center;
  gap: 5px;
  width: 100%;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  overscroll-behavior-x: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;

  &::-webkit-scrollbar {
    display: none;
  }
}

.quick-nav__item {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: baseline;
  justify-content: center;
  gap: 4px;
  height: 38px;
  padding: 0 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  line-height: 36px;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  transition: color 0.18s, background-color 0.18s, border-color 0.18s;

  &:hover {
    background: #f4f6f8;
    color: var(--el-text-color-primary, #303133);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: -2px;
  }

  &.is-active {
    border-bottom-color: var(--el-color-primary);
    background: var(--el-color-primary-light-9, #ecf5ff);
    color: var(--el-color-primary);
    font-weight: 600;
  }
}

.quick-nav__count {
  color: #a8abb2;
  font-size: 12px;
  font-weight: 400;
  font-variant-numeric: tabular-nums;
}

.quick-nav__item.is-active .quick-nav__count {
  color: inherit;
  opacity: 0.68;
}

.calendar-toolbar__divider {
  flex: 0 0 1px;
  width: 1px;
  height: 20px;
  background: var(--el-border-color-lighter, #ebeef5);
}

.calendar-toolbar__controls {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.calendar-toolbar__source--single {
  flex: 0 0 auto;
  color: #a8abb2;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  user-select: none;
}

.calendar-toolbar__source--multi {
  flex: 0 0 104px;
  width: 104px;
}

.calendar-toolbar__refresh-anchor {
  display: inline-flex;
  flex: 0 0 auto;
}

.calendar-toolbar__refresh {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--el-text-color-regular, #606266);
  cursor: pointer;
  touch-action: manipulation;
  transition: color 0.18s, background-color 0.18s;

  .el-icon {
    font-size: 18px;
  }

  &:hover:not(:disabled) {
    background: #f2f4f7;
    color: var(--el-color-primary);
  }

  &:active:not(:disabled) {
    background: #e9edf2;
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }

  &:disabled {
    color: #a8abb2;
    cursor: wait;
    opacity: 0.8;
  }

  &.is-refreshing .el-icon {
    animation: calendar-refresh-spin 0.9s linear infinite;
  }
}

@keyframes calendar-refresh-spin {
  to {
    transform: rotate(360deg);
  }
}

.calendar-toolbar__season {
  display: flex;
  flex: 0 0 168px;
  width: 168px;
  min-width: 168px;
}

.calendar-toolbar__season :deep(.season-picker) {
  width: 100%;
  min-width: 0;
}

.calendar-toolbar__season :deep(.season-picker__trigger) {
  width: 100%;
  min-width: 0;
  height: 36px;
  padding: 0 10px 0 12px;
}

.calendar-content {
  min-width: 0;
  padding: 20px max(var(--calendar-gutter), calc((100% - var(--calendar-content-max)) / 2)) 32px;
}

.calendar-skeleton {
  padding: 0;
}

.calendar-state {
  padding: 36px 0;
}

.calendar-page .weekday-section {
  min-width: 0;
  margin: 0 0 30px;
  scroll-margin-top: calc(var(--calendar-toolbar-height, 56px) + 16px);

  &:last-child {
    margin-bottom: 0;
  }
}

.calendar-page .weekday-header {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 38px;
  margin-bottom: 10px;
}

.calendar-page .weekday-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0;
  padding: 0;
  border: 0;
  color: #303133;
  font-size: 17px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: 0.01em;
}

.weekday-title__today {
  color: #a8abb2;
  font-size: 12px;
  font-weight: 400;
  line-height: 1;
}

.weekday-count {
  margin-left: auto;
  color: #909399;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.calendar-page .card-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  min-width: 0;
}

.calendar-page :deep(.bangumi-card) {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
  overflow: hidden;
  border: 1px solid #e9ebef;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
  cursor: pointer;
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}

.calendar-page :deep(.bangumi-card:hover) {
  transform: translateY(-2px);
  border-color: #dfe3e8;
  box-shadow: 0 8px 20px rgba(16, 24, 40, 0.08);
}

.calendar-page :deep(.bangumi-card .el-card__body) {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  padding: 0;
}

.calendar-page :deep(.bangumi-card--gray) {
  filter: grayscale(1);
  opacity: 0.68;
}

.calendar-page :deep(.bangumi-card--gray:hover) {
  opacity: 0.82;
}

.calendar-card__cover {
  position: relative;
  width: 100%;
  aspect-ratio: 3 / 4;
  overflow: hidden;
  background: #eef0f3;
}

.calendar-card__cover-image {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.calendar-card__type {
  position: absolute;
  top: 6px;
  left: 6px;
  padding: 1px 5px;
  border-radius: 3px;
  background: rgba(28, 32, 38, 0.64);
  color: #fff;
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
  letter-spacing: 0.02em;
  backdrop-filter: blur(4px);
}

.calendar-card__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  padding: 9px 10px 10px;
}

.calendar-card__title {
  display: -webkit-box;
  height: calc(1.42em * 2);
  overflow: hidden;
  color: #303133;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.42;
  overflow-wrap: anywhere;
  word-break: break-word;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.calendar-card__meta {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  height: 20px;
  margin-top: 6px;
  overflow: hidden;
}

.calendar-card__subscribed,
.calendar-card__gray-state {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 3px;
  font-size: 11px;
  line-height: 1.4;
  white-space: nowrap;
}

.calendar-card__updated {
  flex: 0 1 auto;
  min-width: 0;
  margin-left: auto;
  overflow: hidden;
  color: #909399;
  font-size: 10px;
  line-height: 1.4;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}

.calendar-card__subscribed {
  background: #edf6f0;
  color: #4b7d5d;
}

.calendar-card__gray-state {
  background: #f2f3f5;
  color: #868b93;
}

.calendar-card__meta :deep(.season-display) {
  /* 先收缩季度摘要（保留 18px 以容纳 ⋯ 触发器），空间耗尽后才收缩右侧更新时间。 */
  flex: 0 10000 auto;
  min-width: 18px;
  overflow: hidden;
}

.calendar-card__meta :deep(.season-summary-tag) {
  --el-tag-bg-color: #f3f4f6;
  --el-tag-border-color: transparent;
  --el-tag-text-color: #868b93;
  height: 20px;
  padding: 0 4px 0 6px;
  border-radius: 3px;
  font-size: 11px;
  line-height: 20px;
  white-space: nowrap;
}

.calendar-card__meta :deep(.season-summary-text) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow-wrap: normal;
}

.calendar-card__meta :deep(.season-more-trigger) {
  padding: 0 1px;
  font-size: 11px;
}

@media (min-width: 768px) {
  .calendar-page {
    --calendar-gutter: 24px;
  }

  .calendar-page .card-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
  }
}

@media (min-width: 1024px) {
  .calendar-page {
    --calendar-gutter: 32px;
  }

  .calendar-page .card-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (min-width: 1280px) {
  .calendar-page .card-grid {
    grid-template-columns: repeat(6, minmax(0, 1fr));
    gap: 12px;
  }

  .calendar-card__body {
    padding: 8px 8px 9px;
  }

  .calendar-card__meta {
    gap: 2px;
  }

  .calendar-card__subscribed,
  .calendar-card__gray-state {
    padding: 1px 3px;
  }

  .calendar-card__meta :deep(.season-summary-tag) {
    padding: 0 4px 0 6px;
    font-size: 10.5px;
  }

  .calendar-card__meta :deep(.season-more-trigger) {
    padding: 0 1px;
    font-size: 10.5px;
  }
}

@media (min-width: 1440px) {
  .calendar-page .card-grid {
    grid-template-columns: repeat(7, minmax(0, 1fr));
  }
}

@media (min-width: 768px) and (max-width: 1023px) {
  .calendar-toolbar__source--single {
    display: none;
  }

  .calendar-toolbar__season {
    flex-basis: 150px;
    width: 150px;
    min-width: 150px;
  }
}

@media (min-width: 768px) and (pointer: coarse) {
  .quick-nav__item {
    height: 44px;
    min-height: 44px;
    line-height: 42px;
  }

  .calendar-toolbar__refresh {
    width: 44px;
    height: 44px;
  }

  .calendar-toolbar__season :deep(.season-picker__trigger) {
    height: 44px;
  }
}

@media (max-width: 767px) {
  .calendar-toolbar {
    flex-wrap: wrap;
    align-content: center;
    gap: 4px 0;
    height: auto;
    min-height: 104px;
    padding: 8px max(var(--calendar-gutter), calc((100% - var(--calendar-content-max)) / 2)) 3px;
  }

  .calendar-toolbar__controls {
    order: 1;
    flex: 0 0 100%;
    gap: 8px;
    width: 100%;
    min-width: 0;
  }

  .calendar-toolbar__nav,
  .calendar-toolbar__nav--empty {
    order: 2;
    flex: 1 0 100%;
    width: 100%;
    min-height: 44px;
    height: 44px;
  }

  .calendar-toolbar__divider,
  .calendar-toolbar__source--single {
    display: none;
  }

  .calendar-toolbar__source--multi {
    order: 0;
    flex: 0 0 96px;
    width: 96px;
  }

  .calendar-toolbar__season {
    order: 1;
    flex: 1 1 auto;
    width: auto;
    min-width: 0;
  }

  .calendar-toolbar__season :deep(.season-picker__trigger) {
    height: 44px;
    padding: 0 12px;
    font-size: 15px;
  }

  .calendar-toolbar__refresh-anchor {
    order: 2;
  }

  .calendar-toolbar__refresh {
    width: 44px;
    height: 44px;

    .el-icon {
      font-size: 20px;
    }
  }

  .quick-nav__scroller {
    gap: 6px;
  }

  .quick-nav__item {
    height: 44px;
    min-height: 44px;
    padding: 0 12px;
    font-size: 13px;
    line-height: 42px;
  }

  .calendar-content {
    padding-top: 16px;
    padding-bottom: 24px;
  }

  .calendar-state {
    padding: 28px 0;
  }

  .calendar-page .weekday-section {
    margin-bottom: 22px;
  }

  .calendar-page .weekday-header {
    height: 36px;
    margin-bottom: 8px;
  }

  .calendar-page .weekday-title {
    font-size: 16px;
  }

  .calendar-card__body {
    padding: 8px 8px 9px;
  }

  .calendar-card__title {
    font-size: 12.5px;
  }

  .calendar-card__meta {
    gap: 3px;
    margin-top: 5px;
  }
}

@media (max-width: 399px) {
  .calendar-card__meta {
    gap: 1px;
  }

  .calendar-card__updated {
    font-size: 9.5px;
  }

  .calendar-card__subscribed,
  .calendar-card__gray-state {
    padding: 1px 2px;
  }

  .calendar-card__meta :deep(.season-summary-tag) {
    padding: 0 2px 0 3px;
  }

  .calendar-card__meta :deep(.season-more-trigger) {
    padding: 0;
  }

  .calendar-card__meta :deep(.season-display) {
    /* 极窄双列卡片优先保留更新时间，季度摘要通过 ⋯ 触发器查看完整列表。 */
    min-width: 13px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .calendar-toolbar__refresh.is-refreshing .el-icon {
    animation: none;
  }

  .quick-nav__item,
  .calendar-toolbar__refresh,
  .calendar-page :deep(.bangumi-card) {
    transition-duration: 0.01ms;
  }

  .calendar-page :deep(.bangumi-card:hover) {
    transform: none;
  }
}
</style>
