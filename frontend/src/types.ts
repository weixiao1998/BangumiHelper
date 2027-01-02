/** 过滤规则字段：组默认规则与订阅自定义规则共用同一形状。 */
export interface FilterRuleFields {
  include_keywords: string | null
  exclude_keywords: string | null
  subtitle_groups: string | null
  language: string | null
  regex_pattern: string | null
  min_episode: number | null
  max_episode: number | null
}

/** 订阅响应里嵌套的组摘要。 */
export interface SubscriptionGroupBrief {
  id: number
  name: string
  status: number
}

/** 订阅组完整信息（含组默认规则与组 RSS token）。 */
export interface SubscriptionGroup extends FilterRuleFields {
  id: number
  user_id: number
  name: string
  description: string | null
  status: number
  rss_token: string | null
  created_at: string
  updated_at: string
}

/** 订阅关联的番剧摘要。 */
export interface SubscriptionBangumi {
  id: number
  name: string
  cover: string
  subtitle_groups?: string | null
  update_time?: string
  data_source?: string
  start_date?: string | null
  source_updated_at?: string | null
  is_gray?: boolean | null
  is_unaired?: boolean
}

/** 一条番剧订阅。 */
export interface Subscription {
  id: number
  user_id: number
  group_id: number
  status: number
  filter_mode: 'inherit' | 'custom' | string
  group: SubscriptionGroupBrief
  bangumi: SubscriptionBangumi
  filter: FilterRuleFields | null
}

/** 订阅工作区里的本地剧集条目（只读，不触发上游抓取）。 */
export interface SubscriptionEpisodeItem {
  id: number
  title: string
  subtitle_group: string | null
  file_size: number | null
  published_at: string | null
  magnet_url: string | null
  torrent_url: string | null
  matches_rules: boolean
}

/** 字幕组分面：本地总数与当前生效规则命中数。 */
export interface SubscriptionSubtitleGroupFacet {
  subtitle_group: string
  total_count: number
  matched_count: number
}

export interface SubscriptionEpisodesResponse {
  items: SubscriptionEpisodeItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
  matched_total: number
  all_total: number
  subtitle_groups: SubscriptionSubtitleGroupFacet[]
}

export type SearchMode = 'bangumi' | 'episode'

/** 单集资源搜索结果条目。 */
export interface EpisodeSearchItem {
  id: string
  title: string
  episode_number: number
  bangumi_id: string | null
  bangumi_title: string | null
  subtitle_group: string | null
  subtitle_group_id: string | null
  size: string | null
  file_size: number | null
  published_at: string | null
  magnet_url: string | null
  torrent_url: string | null
  hash: string | null
}

export interface EpisodeSearchResponse {
  mode: 'episode'
  items: EpisodeSearchItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
  warning: string | null
}

/** 番剧模式搜索结果卡片。 */
export interface BangumiSearchItem {
  bangumi_id: string
  local_id: number | null
  name: string
  cover: string | null
  type: string | null
  update_time: string
  seasons: string[]
  is_subscribed: boolean
  in_library: boolean
  matched_episode_count: number
  latest_match_at: string | null
  start_date: string | null
  source_updated_at: string | null
  is_gray: boolean | null
  is_unaired: boolean
  subtitle_groups: string | null
}

export interface BangumiSearchResponse {
  mode: 'bangumi'
  items: BangumiSearchItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
  truncated: boolean
  upstream_more_unaggregated: boolean
  warning: string | null
}

export type SearchResponse = EpisodeSearchResponse | BangumiSearchResponse

/** ensure 接口返回的本地番剧详情摘要（供搜索卡片就地更新）。 */
export interface BangumiDetailPayload {
  id: number
  name: string
  cover: string | null
  update_time: string
  data_source: string
  subtitle_groups?: string | null
  seasons: string[]
  start_date?: string | null
  source_updated_at?: string | null
  is_gray?: boolean | null
  is_unaired?: boolean
}
