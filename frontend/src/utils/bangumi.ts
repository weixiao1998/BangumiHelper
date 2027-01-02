/** 番剧展示辅助：类型角标、灰色状态与季度折叠，供日历与详情页共用。 */

const SEASON_ORDER = ['春', '夏', '秋', '冬']
// 同一年内实际播出顺序：冬（1-3 月）→ 春 → 夏 → 秋（10-12 月）
const SEASON_CHRONOLOGICAL_RANK: Record<string, number> = {
  冬: 0,
  春: 1,
  夏: 2,
  秋: 3,
}

const TYPE_LABELS: Record<string, string> = {
  movie: '剧场版',
  '剧场版': '剧场版',
  ova: 'OVA',
  web: 'WEB',
}

const TV_UPDATE_KEYS = new Set(['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'tv'])

export interface SeasonEntry {
  label: string
  year: number
  season: string
  order: number
}

export interface GrayState {
  kind: 'unaired' | 'no_resources'
  label: string
}

/** 现有 update_time 中 Movie/OVA/WEB 是类型分组键；返回对应中文角标，TV 返回 null。 */
export function typeBadgeLabel(updateTime: string | null | undefined): string | null {
  return TYPE_LABELS[(updateTime || '').trim().toLowerCase()] || null
}

/** 搜索卡片类型角标：Movie/OVA/WEB 沿用现有语义，星期分组与 TV 显示 TV。 */
export function searchTypeBadgeLabel(updateTime: string | null | undefined): string | null {
  const badge = typeBadgeLabel(updateTime)
  if (badge) return badge
  const key = (updateTime || '').trim().toLowerCase()
  return TV_UPDATE_KEYS.has(key) ? 'TV' : null
}

/** 区分未开播与已开播但暂无资源；旧数据 is_gray=null 不视为灰卡。 */
export function grayState(item: { is_gray?: boolean | null; is_unaired?: boolean }): GrayState | null {
  if (item.is_unaired === true) {
    return { kind: 'unaired', label: '未开播' }
  }
  if (item.is_gray === true) {
    return { kind: 'no_resources', label: '已开播 · 暂无资源' }
  }
  return null
}

export function parseSeasons(seasons: string[]): SeasonEntry[] {
  const seen = new Set<string>()
  const entries: SeasonEntry[] = []
  for (const raw of seasons || []) {
    const match = String(raw).trim().match(/^(\d{4})\s+(春|夏|秋|冬)$/)
    if (!match) continue
    const label = `${match[1]} ${match[2]}`
    if (seen.has(label)) continue
    seen.add(label)
    entries.push({
      label,
      year: Number(match[1]),
      season: match[2],
      order: SEASON_ORDER.indexOf(match[2]),
    })
  }
  return entries
}

/** 按时间倒序排列（最近季度在前），供卡片/详情默认展示最近两个季度。 */
export function sortSeasonsByRecent(seasons: string[]): string[] {
  return [...parseSeasons(seasons)]
    .sort(
      (a, b) =>
        b.year - a.year ||
        SEASON_CHRONOLOGICAL_RANK[b.season] - SEASON_CHRONOLOGICAL_RANK[a.season],
    )
    .map((entry) => entry.label)
}

export interface SeasonDisplayState {
  all: string[]
  visible: string[]
  hasOverflow: boolean
}

/** 季度标签/浮层共用的展示状态：去重并按最新在前排序，默认仅展示最近两季。 */
export function getSeasonDisplayState(seasons: string[], limit = 2): SeasonDisplayState {
  const all = sortSeasonsByRecent(seasons)
  const visible = all.slice(0, Math.max(0, limit))
  return {
    all,
    visible,
    hasOverflow: all.length > visible.length,
  }
}

export function getRecentSeasons(seasons: string[], limit = 2): { visible: string[]; hiddenCount: number } {
  const { all, visible } = getSeasonDisplayState(seasons, limit)
  return {
    visible,
    hiddenCount: Math.max(0, all.length - visible.length),
  }
}

/** 把若干季度合并成紧凑标签，如 "2026 秋 / 2027 冬"、"2026 秋·冬"；只格式化传入的季度。 */
export function formatSeasons(seasons: string[]): string {
  const byYear: Record<number, SeasonEntry[]> = {}
  for (const entry of parseSeasons(seasons)) {
    ;(byYear[entry.year] ||= []).push(entry)
  }
  return Object.keys(byYear)
    .map(Number)
    .sort((a, b) => a - b)
    .map((year) => {
      const quarters = [...byYear[year]]
        .sort((a, b) => a.order - b.order)
        .map((entry) => entry.season)
      return `${year} ${quarters.join('·')}`
    })
    .join(' / ')
}

/** 按传入顺序格式化季度（用于已按最新在前的列表），同一年内连续季度合并为 "2026 冬·秋"。 */
export function formatSeasonsInOrder(seasons: string[]): string {
  const groups: { year: number; quarters: string[] }[] = []
  for (const entry of parseSeasons(seasons)) {
    const last = groups[groups.length - 1]
    if (last && last.year === entry.year) {
      last.quarters.push(entry.season)
    } else {
      groups.push({ year: entry.year, quarters: [entry.season] })
    }
  }
  return groups
    .map(({ year, quarters }) => `${year} ${quarters.join('·')}`)
    .join(' / ')
}
