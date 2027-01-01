import dayjs from 'dayjs'
import utc from 'dayjs/plugin/utc'

dayjs.extend(utc)

const BEIJING_UTC_OFFSET_MINUTES = 8 * 60

/**
 * 把后端返回的 UTC 时间统一格式化为北京时间。
 *
 * 蜜柑 API 的无偏移时间已在后端按 UTC 解析；这里先按 UTC 解释，再固定按 +08:00 展示，
 * 不做二次时区偏移（例如 UTC 18:19 → 北京时间次日 02:19）。
 */
export function formatBeijingTime(value: string | null | undefined): string {
  if (!value) return '-'
  return dayjs.utc(value).utcOffset(BEIJING_UTC_OFFSET_MINUTES).format('YYYY-MM-DD HH:mm')
}
