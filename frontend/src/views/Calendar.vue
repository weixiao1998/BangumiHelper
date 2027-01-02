<template>
  <div class="page-container">
    <div class="page-header">
      <h2>番剧日历</h2>
      <div class="actions">
        <el-select v-model="dataSource" placeholder="选择数据源" style="width: 150px" @change="fetchCalendar">
          <el-option label="蜜柑计划" value="mikan" />
        </el-select>
        <el-select v-model="year" placeholder="年份" style="width: 110px" @change="handleYearChange">
          <el-option v-for="y in yearOptions" :key="y" :label="`${y} 年`" :value="y" />
        </el-select>
        <el-select v-model="season" placeholder="季度" style="width: 110px" @change="handleSeasonChange">
          <el-option v-for="s in seasonOptions" :key="s.value" :label="s.label" :value="s.value" />
        </el-select>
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

    <el-skeleton v-if="loading" :rows="10" animated />

    <template v-else>
      <div v-for="day in calendarData" :key="day.weekday" class="weekday-section">
        <h3 class="weekday-title">
          {{ weekdayNames[day.weekday] || day.weekday }}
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
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { bangumiApi } from '@/api'
import SeasonTags from '@/components/SeasonTags.vue'
import { useUserStore } from '@/stores/user'
import { coverSrcset, coverThumb } from '@/utils/cover'
import { grayState, typeBadgeLabel } from '@/utils/bangumi'
import {
  buildCalendarYearOptions,
  calendarQueryForSelection,
  getSeasonOptionsForYear,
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

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const loading = ref(false)
const refreshing = ref(false)
const dataSource = ref('mikan')
const calendarData = ref<CalendarDay[]>([])

const initialSelection = resolveCalendarSelection(route.query.year, route.query.season)
const year = ref(initialSelection.year)
const season = ref<AnimeSeason>(initialSelection.season)
const yearOptions = computed(() => buildCalendarYearOptions())
const seasonOptions = computed(() => getSeasonOptionsForYear(year.value))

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

function todayWeekdayKey(): string {
  return getShanghaiWeekday()
}

function isToday(weekday: string): boolean {
  return (weekday || '').toLowerCase() === todayWeekdayKey()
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

let calendarRequestId = 0

async function fetchCalendar() {
  const requestId = ++calendarRequestId
  const requestYear = year.value
  const requestSeason = season.value
  loading.value = true
  try {
    const response = await bangumiApi.getCalendar(dataSource.value, requestYear, requestSeason)
    if (requestId !== calendarRequestId) return
    calendarData.value = sortFromToday(response.data)
  } catch {
    // Error handled by interceptor
  } finally {
    if (requestId === calendarRequestId) loading.value = false
  }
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

function queryString(value: unknown): string | undefined {
  if (Array.isArray(value)) return queryString(value[0])
  return typeof value === 'string' ? value : undefined
}

function calendarQueryMatches(selection: SeasonSelection): boolean {
  const target = calendarQueryForSelection(selection)
  return queryString(route.query.year) === target.year
    && queryString(route.query.season) === target.season
}

function buildCalendarQuery(selection: SeasonSelection): Record<string, string | string[]> {
  const query: Record<string, string | string[]> = {}
  for (const [key, value] of Object.entries(route.query)) {
    if (key === 'year' || key === 'season' || value == null) continue
    if (typeof value === 'string') {
      query[key] = value
    } else if (Array.isArray(value)) {
      query[key] = value.filter((item): item is string => item !== null)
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

function selectSeason(selection: SeasonSelection) {
  year.value = selection.year
  season.value = selection.season
  void navigateCalendarQuery(selection, 'push')
  void fetchCalendar()
}

function handleYearChange(nextYear: number) {
  if (!yearOptions.value.includes(nextYear)) return
  const options = getSeasonOptionsForYear(nextYear)
  const nextSeason = options.some(option => option.value === season.value)
    ? season.value
    : options[0]?.value
  if (!nextSeason) return
  selectSeason({ year: nextYear, season: nextSeason })
}

function handleSeasonChange(nextSeason: string) {
  if (!isAnimeSeason(nextSeason)) return
  const selection: SeasonSelection = { year: year.value, season: nextSeason }
  if (!isArrivedSeason(selection)) return
  selectSeason(selection)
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
  if (changed) void fetchCalendar()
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
</script>

<style scoped lang="scss">
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;

  h2 {
    margin: 0;
  }

  .actions {
    display: flex;
    gap: 12px;
  }
}
</style>
