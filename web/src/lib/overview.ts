/** The start page's figures. Kept while the user is in a chat, so that they are there again
 * at once; every visit asks for new ones. */
import { ref } from 'vue'
import { call } from './api'

export type Week = {
  is_last_week: boolean
  days: { date: string; orders: number; revenue: number }[]
  orders: number
  revenue: number
  average: number
  previous_revenue: number | null
  top_items: { name: string; quantity: number }[]
}

/** undefined: not known yet. null: there is nothing to show. */
export const week = ref<Week | null>()

export async function loadWeek() {
  try {
    week.value = (await call<{ week: Week | null }>('GET', 'overview')).week
  } catch {
    // The questions still work, and the Data page says what is wrong.
    week.value ??= null
  }
}

/** "+8% on the week before" */
export function change({ revenue, previous_revenue: before }: Week): string {
  if (!before) return ''
  const percent = Math.round((revenue / before - 1) * 100)
  if (!percent) return 'the same as the week before'
  return `${percent > 0 ? '+' : '−'}${Math.abs(percent)}% on the week before`
}

const format = (options: Intl.DateTimeFormatOptions) => (date: string) =>
  new Intl.DateTimeFormat('en-GB', { ...options, timeZone: 'UTC' }).format(new Date(date))
export const dayName = format({ weekday: 'long' })
export const shortDay = format({ weekday: 'short' })
export const dayMonth = format({ day: 'numeric', month: 'short' })
