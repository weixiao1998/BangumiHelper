<template>
  <div class="page-container">
    <div class="page-header">
      <h2>番剧日历</h2>
      <div class="actions">
        <el-select v-model="dataSource" placeholder="选择数据源" style="width: 150px" @change="fetchCalendar">
          <el-option label="蜜柑计划" value="mikan" />
        </el-select>
        <el-select v-model="year" placeholder="年份" style="width: 110px" @change="fetchCalendar">
          <el-option v-for="y in yearOptions" :key="y" :label="`${y} 年`" :value="y" />
        </el-select>
        <el-select v-model="season" placeholder="季度" style="width: 110px" @change="fetchCalendar">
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
            @click="router.push(`/bangumi/${bangumi.id}`)"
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
                <el-tag
                  v-if="bangumi.seasons && bangumi.seasons.length"
                  type="info"
                  size="small"
                  class="season-tag"
                >
                  {{ formatSeasons(visibleSeasons(bangumi)) }}
                </el-tag>
                <button
                  v-if="hiddenSeasonCount(bangumi) > 0"
                  type="button"
                  class="seasons-toggle"
                  :aria-expanded="isSeasonsExpanded(bangumi.id)"
                  @click.stop="toggleSeasons(bangumi.id)"
                >
                  {{ isSeasonsExpanded(bangumi.id) ? '收起' : `+${hiddenSeasonCount(bangumi)}` }}
                </button>
              </div>
            </div>
          </el-card>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { bangumiApi } from '@/api'
import { useUserStore } from '@/stores/user'
import { coverSrcset, coverThumb } from '@/utils/cover'
import { formatSeasons, getRecentSeasons, grayState, typeBadgeLabel } from '@/utils/bangumi'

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
const userStore = useUserStore()

const loading = ref(false)
const refreshing = ref(false)
const dataSource = ref('mikan')
const calendarData = ref<CalendarDay[]>([])
const expandedSeasons = ref<Set<number>>(new Set())

const initialShanghaiDate = getShanghaiDateParts()
const year = ref(initialShanghaiDate.year)
const season = ref(seasonFromMonth(initialShanghaiDate.month))
const yearOptions = buildYearOptions()
const seasonOptions = [
  { value: '春', label: '春季' },
  { value: '夏', label: '夏季' },
  { value: '秋', label: '秋季' },
  { value: '冬', label: '冬季' },
]

function seasonFromMonth(month: number): string {
  if (month >= 1 && month <= 3) return '冬'
  if (month >= 4 && month <= 6) return '春'
  if (month >= 7 && month <= 9) return '夏'
  return '秋'
}

// 与后端 current_anime_season 一致：统一按北京时间 Asia/Shanghai 计算年份、月份和星期，
// 避免浏览器所在时区或 UTC 月初 8 小时错位。
function getShanghaiDateParts(date = new Date()): { year: number; month: number; weekday: string } {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    weekday: 'short',
  }).formatToParts(date)
  const values: Record<string, string> = {}
  for (const part of parts) {
    if (part.type !== 'literal') values[part.type] = part.value
  }
  return {
    year: Number(values.year),
    month: Number(values.month),
    weekday: (values.weekday || '').toLowerCase(),
  }
}

function buildYearOptions(): number[] {
  const now = getShanghaiDateParts().year
  const list: number[] = []
  for (let y = now; y >= now - 6; y--) list.push(y)
  return list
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
  return getShanghaiDateParts().weekday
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

function isSeasonsExpanded(id: number): boolean {
  return expandedSeasons.value.has(id)
}

function toggleSeasons(id: number): void {
  const next = new Set(expandedSeasons.value)
  if (next.has(id)) {
    next.delete(id)
  } else {
    next.add(id)
  }
  expandedSeasons.value = next
}

function visibleSeasons(bangumi: BangumiItem): string[] {
  if (isSeasonsExpanded(bangumi.id)) return bangumi.seasons
  return getRecentSeasons(bangumi.seasons).visible
}

function hiddenSeasonCount(bangumi: BangumiItem): number {
  return getRecentSeasons(bangumi.seasons).hiddenCount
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

async function fetchCalendar() {
  loading.value = true
  try {
    const response = await bangumiApi.getCalendar(dataSource.value, year.value, season.value)
    expandedSeasons.value = new Set()
    calendarData.value = sortFromToday(response.data)
  } catch {
    // Error handled by interceptor
  } finally {
    loading.value = false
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

onMounted(() => {
  fetchCalendar()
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
