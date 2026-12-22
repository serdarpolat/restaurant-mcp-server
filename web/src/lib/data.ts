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
  own_data: boolean
  not_recorded: Record<string, string>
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

export type FileKind = 'menu' | 'orders' | 'order_lines'

export const FILES: { kind: FileKind; label: string; hint: string }[] = [
  { kind: 'menu', label: 'Menu', hint: 'One row per item: item, category, price.' },
  {
    kind: 'orders',
    label: 'Orders',
    hint: 'One row per order: order_id, opened_at, channel. Staff, payment method and more are optional.',
  },
  {
    kind: 'order_lines',
    label: 'Order lines',
    hint: 'One row per item in an order: order_id, item, quantity, unit_price.',
  },
]

export type ImportReport = {
  ok: boolean
  problems: { file: FileKind; row: number | null; column: string | null; message: string }[]
  problem_count: number
  warnings: string[]
  ignored_columns: Partial<Record<FileKind, string[]>>
  menu_items: number
  orders: number
  order_lines: number
  first_order: string | null
  last_order: string | null
  revenue: number | null
  not_recorded: string[]
}

const MAX_BYTES = 48 * 1024 * 1024

/** The bytes as they are: the server finds out the text encoding. */
async function base64(file: File): Promise<string> {
  if (file.size > MAX_BYTES) throw new Error(`${file.name} is larger than 48 MB.`)
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(new Error(`${file.name} cannot be read. Choose it again.`))
    reader.readAsDataURL(file)
  })
  return url.slice(url.indexOf(',') + 1)
}

async function send(path: string, files: Record<FileKind, File>): Promise<ImportReport> {
  const [menu, orders, order_lines] = await Promise.all(
    [files.menu, files.orders, files.order_lines].map(base64),
  )
  return call('POST', path, { menu, orders, order_lines })
}

export const checkFiles = (files: Record<FileKind, File>) => send('data/import/check', files)

export async function importFiles(files: Record<FileKind, File>): Promise<ImportReport> {
  making.value = true
  try {
    const report = await send('data/import', files)
    await loadStatus()
    return report
  } finally {
    making.value = false
  }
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
