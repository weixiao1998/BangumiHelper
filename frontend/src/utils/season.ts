/** 动画季度选择与校验：前后端统一按 Asia/Shanghai 与 冬→春→夏→秋 顺序计算。 */

export type AnimeSeason = '冬' | '春' | '夏' | '秋'

// 同一年内的实际播出顺序：冬（1-3 月）→ 春 → 夏 → 秋（10-12 月）
export const ANIME_SEASON_ORDER: AnimeSeason[] = ['冬', '春', '夏', '秋']

export const ANIME_SEASON_LABELS: Record<AnimeSeason, string> = {
  冬: '冬季',
  春: '春季',
  夏: '夏季',
  秋: '秋季',
}

// 历史年份的下拉展示顺序沿用原来的 春/夏/秋/冬
export const ANIME_SEASON_OPTIONS: { value: AnimeSeason; label: string }[] = [
  { value: '春', label: ANIME_SEASON_LABELS['春'] },
  { value: '夏', label: ANIME_SEASON_LABELS['夏'] },
  { value: '秋', label: ANIME_SEASON_LABELS['秋'] },
  { value: '冬', label: ANIME_SEASON_LABELS['冬'] },
]

export const CALENDAR_YEAR_SPAN = 6
export const HISTORY_MIN_YEAR = 1970

export interface SeasonSelection {
  year: number
  season: AnimeSeason
}

export function getShanghaiDateParts(date = new Date()): { year: number; month: number } {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
  }).formatToParts(date)
  const values: Record<string, string> = {}
  for (const part of parts) {
    if (part.type !== 'literal') values[part.type] = part.value
  }
  return {
    year: Number(values.year),
    month: Number(values.month),
  }
}

export function seasonFromMonth(month: number): AnimeSeason {
  if (month >= 1 && month <= 3) return '冬'
  if (month >= 4 && month <= 6) return '春'
  if (month >= 7 && month <= 9) return '夏'
  return '秋'
}

/** 以 Asia/Shanghai 当前时间计算正在播放的季度。 */
export function getCurrentSeason(now = new Date()): SeasonSelection {
  const { year, month } = getShanghaiDateParts(now)
  return { year, season: seasonFromMonth(month) }
}

export function isAnimeSeason(value: unknown): value is AnimeSeason {
  return typeof value === 'string' && (ANIME_SEASON_ORDER as string[]).includes(value)
}

export function seasonRank(season: AnimeSeason): number {
  return ANIME_SEASON_ORDER.indexOf(season)
}

/** 按播出时间升序比较两个季度（冬→春→夏→秋，跨年先比年份）。 */
export function compareSeasons(a: SeasonSelection, b: SeasonSelection): number {
  return a.year - b.year || seasonRank(a.season) - seasonRank(b.season)
}

/** 该季度是否已经到来（当前季或更早）。 */
export function isArrivedSeason(selection: SeasonSelection, now = new Date()): boolean {
  return compareSeasons(selection, getCurrentSeason(now)) <= 0
}

/**
 * 指定年份可选的季度。
 * 历史年份保留全部四季；当前年只保留已到来/当前及以前的季度；未来年份不提供选项。
 */
export function getSeasonOptionsForYear(
  year: number,
  now = new Date(),
): { value: AnimeSeason; label: string }[] {
  const current = getCurrentSeason(now)
  if (year > current.year) return []
  if (year < current.year) return ANIME_SEASON_OPTIONS
  return ANIME_SEASON_ORDER.slice(0, seasonRank(current.season) + 1).map(
    season => ({ value: season, label: ANIME_SEASON_LABELS[season] }),
  )
}

/**
 * 切换年份时决定默认季度：优先保留当前已选季度（若在新年份可选），
 * 否则优先回退到当前季，最后兜底新年的最后一个可选季度。
 */
export function pickPreferredSeason(
  year: number,
  selectedSeason: AnimeSeason,
  now = new Date(),
): AnimeSeason | undefined {
  const options = getSeasonOptionsForYear(year, now)
  if (options.length === 0) return undefined
  if (options.some(option => option.value === selectedSeason)) return selectedSeason
  const currentSeason = getCurrentSeason(now).season
  if (options.some(option => option.value === currentSeason)) return currentSeason
  return options[options.length - 1]?.value
}

/** 日历页可选年份：当前年及往前 CALENDAR_YEAR_SPAN 年，不包含未来年份。 */
export function buildCalendarYearOptions(now = new Date(), span = CALENDAR_YEAR_SPAN): number[] {
  const currentYear = getCurrentSeason(now).year
  const years: number[] = []
  for (let year = currentYear; year >= currentYear - span; year--) years.push(year)
  return years
}

/** 设置页手动刷新可选年份：当前年及历史年份（1970 起），不包含未来年份。 */
export function buildHistoryYearOptions(
  minYear = HISTORY_MIN_YEAR,
  now = new Date(),
): number[] {
  const currentYear = getCurrentSeason(now).year
  const years: number[] = []
  for (let year = currentYear; year >= minYear; year--) years.push(year)
  return years
}

function firstQueryValue(value: unknown): string | undefined {
  if (Array.isArray(value)) return firstQueryValue(value[0])
  return typeof value === 'string' ? value : undefined
}

/**
 * 解析并规范化日历 URL 查询参数。
 * 未来年份/未来季度、非数字年份、非法季度或超出日历可选年份范围时统一回退到当前季。
 * 只提供 year 时沿用当前季；只提供 season 时仅当该季已在当前年到来才采用。
 */
export function resolveCalendarSelection(
  queryYear: unknown,
  querySeason: unknown,
  now = new Date(),
): SeasonSelection {
  const current = getCurrentSeason(now)
  const yearOptions = buildCalendarYearOptions(now)
  const rawYear = firstQueryValue(queryYear)?.trim()
  const rawSeason = firstQueryValue(querySeason)?.trim()

  const parsedYear = rawYear && /^\d{4}$/.test(rawYear) ? Number(rawYear) : null
  const yearValid = parsedYear !== null && yearOptions.includes(parsedYear)
  if (rawYear !== undefined && rawYear !== '' && !yearValid) return current

  const seasonValid = isAnimeSeason(rawSeason)
  if (rawSeason !== undefined && rawSeason !== '' && !seasonValid) return current

  if (!yearValid && rawYear === undefined) {
    if (seasonValid) {
      const candidate: SeasonSelection = { year: current.year, season: rawSeason }
      return isArrivedSeason(candidate, now) ? candidate : current
    }
    return current
  }

  const year = yearValid ? parsedYear : current.year
  const season = seasonValid ? rawSeason : current.season
  const candidate: SeasonSelection = { year, season }
  return isArrivedSeason(candidate, now) ? candidate : current
}

/** 非当前季写入 URL 查询参数；当前季保持默认不带参数。 */
export function calendarQueryForSelection(
  selection: SeasonSelection,
  now = new Date(),
): Record<string, string> {
  const current = getCurrentSeason(now)
  if (selection.year === current.year && selection.season === current.season) return {}
  return {
    year: String(selection.year),
    season: selection.season,
  }
}
