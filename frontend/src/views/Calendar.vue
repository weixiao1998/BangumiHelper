<template>
  <div ref="pageRef" class="page-container calendar-page" :style="pageStyle">
    <div class="page-header">
      <h2>番剧日历</h2>
      <div class="actions">
        <el-select
          v-model="dataSource"
          placeholder="选择数据源"
          class="data-source-select"
          @change="handleDataSourceChange"
        >
          <el-option label="蜜柑计划" value="mikan" />
        </el-select>
        <SeasonPicker
          :model-value="currentSelection"
          :disabled="refreshing"
          @select="handleSeasonSelect"
        />
        <el-button
          v-if="userStore.isAdmin"
          type="primary"
          :loading="refreshing"
          :disabled="refreshing"
          @click="refreshCalendar"
        >
          刷新列表
        </el-button>
      </div>
    </div>

    <nav
      v-if="showQuickNav"
      ref="quickNavRef"
      class="quick-nav"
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
          {{ item.label }} · {{ item.count }}
        </button>
      </div>
    </nav>

    <el-skeleton v-if="loading" class="calendar-skeleton" :rows="10" animated />

    <div v-else-if="loadError" class="calendar-state calendar-state--error" role="alert">
      <el-result icon="error" title="加载失败" sub-title="番剧日历加载失败，请重试">
        <template #extra>
          <el-button type="primary" @click="fetchCalendar">重试</el-button>
        </template>
      </el-result>
    </div>

    <template v-else-if="displayDays.length">
      <div
        v-for="day in displayDays"
        :id="sectionId(normalizeWeekdayKey(day.weekday))"
        :key="normalizeWeekdayKey(day.weekday)"
        :data-weekday-key="normalizeWeekdayKey(day.weekday)"
        class="weekday-section"
      >
        <h3 class="weekday-title">
          {{ weekdayLabel(day.weekday) }}
          <el-tag v-if="isToday(day.weekday)" size="small" effect="plain">今天</el-tag>
        </h3>
        <div class="card-grid">
          <el-card
            v-for="bangumi in day.bangumi_list"
            :key="bangumi.id"
            :class="['bangumi-card', { 'bangumi-card--gray': isGrayCard(bangumi) }]"
            @click="openBangumi(bangumi)"
          >
            <img
              :src="coverThumb(bangumi.cover, 320)"
              :srcset="coverSrcset(bangumi.cover)"
              :alt="bangumi.name"
              class="cover"
              @error="onImgError"
            />
            <div class="info">
              <div class="name" :title="bangumi.name">{{ bangumi.name }}</div>
              <div class="meta">
                <el-tag v-if="bangumi.is_subscribed" type="success" size="small">已订阅</el-tag>
                <el-tag v-if="typeBadgeLabel(bangumi.update_time)" type="warning" size="small">
                  {{ typeBadgeLabel(bangumi.update_time) }}
                </el-tag>
                <el-tag v-if="grayLabel(bangumi)" :type="grayTagType(bangumi)" size="small">
                  {{ grayLabel(bangumi) }}
                </el-tag>
                <SeasonTags
                  v-if="bangumi.seasons && bangumi.seasons.length"
                  :seasons="bangumi.seasons"
                />
              </div>
            </div>
          </el-card>
        </div>
      </div>
    </template>

    <div v-else class="calendar-state calendar-state--empty">
      <el-empty description="该季度暂无番剧数据" :image-size="120" />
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

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const loading = ref(false)
const loadError = ref(false)
const refreshing = ref(false)
const dataSource = ref('mikan')
const calendarData = ref<CalendarDay[]>([])

const pageRef = ref<HTMLElement | null>(null)
const quickNavRef = ref<HTMLElement | null>(null)
const quickNavScrollerRef = ref<HTMLElement | null>(null)
const navHeight = ref(0)
const activeKey = ref('')

const initialSelection = resolveCalendarSelection(route.query.year, route.query.season)
const year = ref(initialSelection.year)
const season = ref<AnimeSeason>(initialSelection.season)
const currentSelection = computed<SeasonSelection>(() => ({ year: year.value, season: season.value }))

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

function grayLabel(bangumi: BangumiItem): string {
  return grayState(bangumi)?.label || ''
}

function grayTagType(bangumi: BangumiItem): 'warning' | 'info' {
  return grayState(bangumi)?.kind === 'unaired' ? 'warning' : 'info'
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
  '--quick-nav-height': `${navHeight.value || 56}px`,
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
  const navOffset = (quickNavRef.value?.offsetHeight ?? navHeight.value) + 18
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

function measureNavHeight() {
  const height = quickNavRef.value?.offsetHeight ?? 0
  if (navHeight.value !== height) navHeight.value = height
}

function handleResize() {
  measureNavHeight()
  void nextTick(() => computeActiveKeyFromScroll())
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
  measureNavHeight()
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
}

function handleNavClick(item: QuickNavItem) {
  const container = scrollRoot ?? findScrollRoot()
  if (!container) return
  const section = document.getElementById(sectionId(item.key))
  if (!section) return

  // 先乐观高亮；点击当前项也要滚回目标顶部，因此不提前返回。
  setActiveKey(item.key)

  const containerRect = container.getBoundingClientRect()
  const sectionRect = section.getBoundingClientRect()
  const navOffset = (quickNavRef.value?.offsetHeight ?? navHeight.value) + 16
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
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px 16px;
  margin-bottom: 20px;

  h2 {
    margin: 0;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    min-width: 0;
  }

  .data-source-select {
    width: 150px;
  }
}

.quick-nav {
  position: sticky;
  top: 0;
  z-index: 20;
  margin: 0 0 16px;
  padding: 8px 0;
  background: #f5f7fa;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.quick-nav__scroller {
  display: flex;
  gap: 8px;
  min-width: 0;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: thin;
  padding-bottom: 2px;
}

.quick-nav__item {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 999px;
  background: #fff;
  color: var(--el-text-color-regular, #606266);
  font: inherit;
  font-size: 13px;
  line-height: 1.2;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  transition: color 0.2s, border-color 0.2s, background-color 0.2s;

  &:hover {
    border-color: var(--el-color-primary-light-5);
    color: var(--el-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }

  &.is-active {
    background: var(--el-color-primary);
    border-color: var(--el-color-primary);
    color: #fff;
    font-weight: 600;
  }
}

.calendar-skeleton {
  padding-top: 4px;
}

.weekday-section {
  scroll-margin-top: calc(var(--quick-nav-height, 56px) + 16px);
}

.calendar-state {
  padding: 24px 0;
}

@media (max-width: 640px) {
  .page-header {
    flex-direction: column;
    align-items: stretch;

    .actions {
      width: 100%;
    }

    .data-source-select {
      flex: 1 1 120px;
      width: auto;
      min-width: 0;
    }
  }

  .quick-nav {
    padding: 8px 0;
  }

  .quick-nav__item {
    min-height: 44px;
    padding: 0 16px;
    font-size: 14px;
  }
}
</style>
