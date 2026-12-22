/** Picks a chart for a tool's result. The figures come from the restaurant's data, never from
 * the model's words. No chart is better than a wrong one: anything unclear gives null. */
import type { ToolPart } from './chat'
import { humanize, isRow, type Row, toNumber } from './results'

export type Point = { label: string; value: number; text: string; time: number | null }
export type Chart = {
  kind: 'bars' | 'columns' | 'line'
  title: string
  unit: string
  period: string
  /** The first and the last day, as ISO dates. */
  days: [string, string] | null
  points: Point[]
  /** Rows the data has beyond the ones drawn. */
  more: number
  total: { value: string; label: string; detail: string } | null
}

const MAX_BARS = 10
const WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
const MONEY = /revenue|sales|profit|spent|cost|value|ticket|tips|price|amount|discount|margin$/

/** Tools whose rows are one list about one thing: where the rows are and what names a row. */
const LISTS: Record<string, { rows: string; label: string[] }> = {
  get_sales_report: { rows: 'rows', label: ['key'] },
  get_top_items: { rows: 'items', label: ['name'] },
  get_menu_performance: { rows: 'items', label: ['item'] },
  get_staff_performance: { rows: 'staff', label: ['name'] },
  get_customer_insights: { rows: 'customers', label: ['customer'] },
  get_item_pairs: { rows: 'pairs', label: ['item_a', 'item_b'] },
}

const isIso = (text: string) => /^\d{4}-\d{2}(-\d{2})?$/.test(text)

function shortDate(iso: string, withYear = false): string {
  const month = iso.length === 7
  return new Intl.DateTimeFormat('en-GB', {
    ...(month ? {} : { day: 'numeric' }),
    month: 'short',
    ...(month || withYear ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  }).format(new Date(month ? `${iso}-01` : iso))
}

function daysOf(result: Row): [string, string] | null {
  const place = isRow(result.period) ? result.period : result
  const [from, to] = [place.date_from, place.date_to]
  if (typeof from !== 'string' || typeof to !== 'string' || !isIso(from) || !isIso(to)) return null
  return [from, to]
}

function periodOf(days: [string, string] | null): string {
  if (!days) return ''
  const [from, to] = days
  return from === to ? shortDate(to, true) : `${shortDate(from)} to ${shortDate(to, true)}`
}

/** Days in common: a corrected second try, not a comparison. */
const overlap = (a: Chart, b: Chart) =>
  !a.days || !b.days || (a.days[0] <= b.days[1] && b.days[0] <= a.days[1])

function unitOf(column: string): string {
  if (column.endsWith('_pct')) return '%'
  if (MONEY.test(column)) return 'TRY'
  return column.includes('minutes') ? 'minutes' : ''
}

const NAMES: Record<string, string> = { dineIn: 'Dine in' }

function labelOf(value: unknown): string {
  const text = String(value)
  if (isIso(text)) return shortDate(text)
  return NAMES[text] ?? (/^[a-z_]+$/.test(text) ? humanize(text) : text)
}

/** Where a label belongs on a time axis: a date, an hour or a weekday. */
function timeOf(value: unknown, column: string): number | null {
  const text = String(value)
  if (isIso(text)) return Date.parse(text.length === 7 ? `${text}-01` : text) / 86_400_000
  if (/^\d{1,2}:00$/.test(text) || (/hour/.test(column) && /^\d{1,2}$/.test(text)))
    return Number.parseInt(text, 10)
  const weekday = WEEKDAYS.indexOf(text.toLowerCase())
  return weekday < 0 ? null : weekday
}

function inOrder(values: number[]): boolean {
  const steps = values.slice(1).map((value, index) => value - values[index]!)
  return steps.every((step) => step >= 0) || steps.every((step) => step <= 0)
}

const numeric = (rows: Row[], column: string) =>
  rows.every((row) => row[column] == null || toNumber(row[column]) !== null) &&
  rows.some((row) => row[column] != null)

function labelsIn(name: string, result: Row, rows: Row[]): string[] | null {
  if (LISTS[name]) return LISTS[name].label
  if (name === 'analyze') {
    const groups = result.group_by
    return Array.isArray(groups) && groups.length === 1 ? groups.map(String) : null
  }
  const columns = Object.keys(rows[0]!)
  const words = columns.filter((column) => !numeric(rows, column))
  if (words.length === 1) return words
  return !words.length && /hour|month|year/.test(columns[0]!) ? [columns[0]!] : null
}

/** What is drawn: the column the rows were asked to be sorted by, or are sorted by. */
function measureIn(part: ToolPart, result: Row, rows: Row[], labels: string[]): string | null {
  const columns = Object.keys(rows[0]!).filter(
    (column) =>
      !labels.includes(column) && !/(^|_)id$|^rank$|^year$/.test(column) && numeric(rows, column),
  )
  const asked = result.sorted_by ?? part.args.sort
  if (typeof asked === 'string') {
    const column = asked.split(' ')[0]!
    return columns.includes(column) ? column : null
  }
  if (part.name === 'get_sales_report') return 'revenue'
  const sorted = columns.find((column) => inOrder(rows.map((row) => toNumber(row[column]) ?? 0)))
  return sorted ?? columns.find((column) => !column.endsWith('_pct')) ?? columns[0] ?? null
}

export function chartOf(part: ToolPart): Chart | null {
  if (part.state !== 'done') return null
  let result: unknown
  try {
    result = JSON.parse(part.result)
  } catch {
    return null
  }
  const list = LISTS[part.name]
  if (!isRow(result) || !(list || ['analyze', 'query_data'].includes(part.name))) return null
  const all = result[list?.rows ?? 'rows']
  if (!Array.isArray(all) || all.length < 2 || !all.every(isRow)) return null
  const labels = labelsIn(part.name, result, all)
  const measure = labels && measureIn(part, result, all, labels)
  if (!labels || !measure) return null

  const rows = all.filter((row) => row[measure] != null && labels.every((l) => row[l] != null))
  const unit = unitOf(measure)
  const points = rows.map((row): Point => {
    const value = toNumber(row[measure])!
    return {
      label: labels.map((label) => labelOf(row[label])).join(' + '),
      value,
      text: value.toLocaleString('en-US', { maximumFractionDigits: Math.abs(value) < 100 ? 1 : 0 }),
      time: labels.length === 1 ? timeOf(row[labels[0]!], labels[0]!) : null,
    }
  })
  if (points.length < 2 || points.some((p) => p.value < 0) || points.every((p) => !p.value))
    return null

  // Days out of order are a ranking ("our five best days"), not a course of time.
  const times = points.map((point) => point.time)
  const overTime =
    times.every((time) => time !== null) &&
    new Set(times).size === times.length &&
    inOrder(times as number[])
  if (overTime) points.sort((a, b) => a.time! - b.time!)
  const days = overTime && isIso(String(rows[0]![labels[0]!]))
  const kind = !overTime ? 'bars' : days && points.length > 4 ? 'line' : 'columns'
  const drawn = kind === 'bars' ? points.slice(0, MAX_BARS) : points
  // One name twice would be two bars that look the same.
  if (new Set(drawn.map((point) => point.label)).size < drawn.length && kind === 'bars') return null

  const span = daysOf(result)
  const total = toNumber(result.total_revenue)
  const orders = toNumber(result.total_orders)
  return {
    kind,
    title: measure === 'key' ? 'Result' : humanize(measure.replace(/_pct$/, '')),
    unit,
    period: periodOf(span),
    days: span,
    points: drawn,
    more: points.length - drawn.length,
    total:
      part.name === 'get_sales_report' && total !== null && orders !== null
        ? {
            value: total.toLocaleString('en-US', { maximumFractionDigits: 0 }),
            label: 'TRY total revenue',
            detail: `${orders.toLocaleString('en-US')} orders`,
          }
        : null,
  }
}

/** At most two: the last result, and the one it is compared with when the same tool gave it. */
export function chartsOf(parts: readonly ToolPart[]): Chart[] {
  const found = parts.flatMap((part) => {
    const chart = chartOf(part)
    return chart ? [{ name: part.name, chart }] : []
  })
  const last = found.at(-1)
  if (!last) return []
  const before = [...found].reverse().find(
    (one) =>
      one.name === last.name &&
      one.chart.kind === last.chart.kind &&
      one.chart.title === last.chart.title &&
      !overlap(one.chart, last.chart),
  )
  return before ? [before.chart, last.chart] : [last.chart]
}

/** The top of a value axis and its steps, in round numbers. */
export function axis(max: number): number[] {
  const rough = max / 3
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= rough)!
  return Array.from({ length: Math.ceil(max / step - 1e-9) + 1 }, (_, index) => index * step)
}
