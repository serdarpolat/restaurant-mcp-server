/** What the restaurant's database holds. Kept outside the page: making new data goes on
 * while the user is somewhere else. */
import { ref } from 'vue'
import { call, messageOf } from './api'

export type DataStatus = {
  tables: { name: string; rows: number }[]
  first_order: string | null
  last_order: string | null
  changes: number
  days: number | null
  created_at: string | null
  auto_refresh: boolean
  auto_refresh_locked: boolean
}

export const status = ref<DataStatus | null>(null)
export const making = ref(false)
export const error = ref('')

async function update(request: () => Promise<DataStatus>) {
  error.value = ''
  try {
    status.value = await request()
  } catch (problem) {
    error.value = messageOf(problem)
  }
}

export const loadStatus = () => update(() => call('GET', 'data'))

export const setAutoRefresh = (enabled: boolean) =>
  update(() => call('PUT', 'data/auto-refresh', { enabled }))

export async function makeNewData(days: number) {
  making.value = true
  await update(() => call('POST', 'data/regenerate', { days }))
  making.value = false
}

/** The restaurant's own date and time, whatever time zone the browser is in. */
export function localDate(iso: string, withTime = false): string {
  const local = new Date(`${iso.slice(0, 19)}Z`)
  return new Intl.DateTimeFormat('en-GB', {
    dateStyle: 'medium',
    ...(withTime ? { timeStyle: 'short' } : {}),
    timeZone: 'UTC',
  }).format(local)
}
