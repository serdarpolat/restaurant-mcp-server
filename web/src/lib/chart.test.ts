import { expect, test } from 'vitest'
import { axis, chartOf, chartsOf } from './chart'
import type { ToolPart } from './chat'
import { renderMarkdown } from './markdown'
import { toNumber } from './results'

const tool = (name: string, result: unknown, args = {}): ToolPart => ({
  kind: 'tool',
  id: name,
  name,
  args,
  state: 'done',
  result: JSON.stringify(result),
})
const days = (from: string, to: string, revenues: string[]) =>
  tool('get_sales_report', {
    date_from: from,
    date_to: to,
    total_orders: 731,
    total_revenue: '1,694,525.25',
    rows: revenues.map((revenue, i) => ({ key: `2026-12-${14 + i}`, orders: 9 - i, revenue })),
  })

test('numbers as the server writes them', () => {
  expect(toNumber('1,694,525.25')).toBe(1694525.25)
  expect(toNumber('12')).toBe(12)
  for (const text of ['1,2', '2026-12-14', '', 'Tea', null]) expect(toNumber(text)).toBeNull()
})

test('revenue by day is a line with its total', () => {
  const chart = chartOf(days('2026-12-14', '2026-12-18', ['5', '1', '3', '1,000.50', '2']))!
  expect(chart).toMatchObject({ kind: 'line', title: 'Revenue', unit: 'TRY' })
  expect(chart.period).toBe('14 Dec to 18 Dec 2026')
  expect(chart.points[3]).toMatchObject({ label: '17 Dec', value: 1000.5, text: '1,001' })
  expect(chart.total).toEqual({ value: '1,694,525', label: 'TRY total revenue', detail: '731 orders' })
})

test('the drawn figure is the one the rows are sorted by', () => {
  const items = [
    { rank: 1, name: 'Tea', quantity: 9, revenue: '10.00' },
    { rank: 2, name: 'Soup', quantity: 5, revenue: '90.00' },
    { rank: 3, name: 'Ayran', quantity: 4, revenue: '20.00' },
  ]
  expect(chartOf(tool('get_top_items', { items }))).toMatchObject({ kind: 'bars', title: 'Quantity' })
  const worst = [
    { item: 'A', revenue: '3', margin_pct: 10 },
    { item: 'B', revenue: '2', margin_pct: 20 },
  ]
  const chart = chartOf(tool('get_menu_performance', { sorted_by: 'margin_pct asc', items: worst }))
  expect(chart).toMatchObject({ title: 'Margin', unit: '%' })
})

test('days that are a ranking are bars, not a course of time', () => {
  const rows = ['2026-12-19', '2026-12-05', '2026-12-12'].map((day, i) => ({ day, orders: 9 - i }))
  expect(chartOf(tool('query_data', { rows }))?.kind).toBe('bars')
  const hours = [11, 12, 13].map((hour) => ({ hour, orders: hour * 2 }))
  expect(chartOf(tool('query_data', { rows: hours }))).toMatchObject({ kind: 'columns', title: 'Orders' })
})

test('no chart when it is unclear what to draw', () => {
  const two = [
    { weekday: 'Monday', channel: 'pickup', revenue: 1 },
    { weekday: 'Monday', channel: 'delivery', revenue: 2 },
  ]
  expect(chartOf(tool('analyze', { group_by: ['weekday', 'channel'], rows: two }))).toBeNull()
  expect(chartOf(tool('query_data', { rows: two }))).toBeNull()
  expect(chartOf(tool('query_data', { rows: [{ name: 'Tea', orders: 1 }] }))).toBeNull()
  const loss = [{ name: 'A', profit: -1 }, { name: 'B', profit: 2 }]
  expect(chartOf(tool('query_data', { rows: loss }))).toBeNull()
  expect(chartOf(tool('get_labor_report', { by_role: two }))).toBeNull()
  expect(chartOf({ ...tool('query_data', {}), result: 'It broke' })).toBeNull()
})

test('two periods are compared, a corrected second try is not', () => {
  const values = ['1', '2', '3', '4', '5']
  const last = days('2026-12-14', '2026-12-20', values)
  expect(chartsOf([days('2026-12-07', '2026-12-13', values), last])).toHaveLength(2)
  const tries = chartsOf([days('2026-12-16', '2026-12-22', values), last])
  expect(tries.map((chart) => chart.days)).toEqual([['2026-12-14', '2026-12-20']])
})

test('the axis ends at a round number above the data', () => {
  expect(axis(248_000)).toEqual([0, 100_000, 200_000, 300_000])
  expect(axis(3)).toEqual([0, 1, 2, 3])
  for (const max of [0.07, 1, 999, 123_456_789]) expect(axis(max).at(-1)).toBeGreaterThanOrEqual(max)
})

test('columns of figures are marked in answers', () => {
  const html = renderMarkdown('| Item | Sum |\n|---|---|\n| Tea | **1,781** TRY |\n| Soup | – |')
  expect(html).toContain('<th class="figure">Sum</th>')
  expect(html).toContain('<th>Item</th>')
})
