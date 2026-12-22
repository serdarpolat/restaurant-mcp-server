import { expect, test } from 'vitest'
import { change, dayMonth, dayName, type Week } from './overview'

const week = (revenue: number, previous_revenue: number | null) =>
  ({ revenue, previous_revenue }) as Week

test('the change is told in whole percent', () => {
  expect(change(week(108, 100))).toBe('+8% on the week before')
  expect(change(week(92, 100))).toBe('−8% on the week before')
  expect(change(week(100.2, 100))).toBe('the same as the week before')
  expect(change(week(100, null))).toBe('')
  expect(change(week(100, 0))).toBe('')
})

test('dates are those of the restaurant in every time zone', () => {
  expect(dayName('2026-12-19')).toBe('Saturday')
  expect(dayMonth('2026-12-19')).toBe('19 Dec')
})
