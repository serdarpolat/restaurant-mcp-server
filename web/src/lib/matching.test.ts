import { expect, test } from 'vitest'
import {
  type Choice,
  closesSameDay,
  columnProblem,
  type Entry,
  type Field,
  firstChoice,
  groupKey,
  groupsOf,
  howToRead,
  type Look,
  needsMatching,
  openCount,
  openSheets,
  sheetName,
  timeProblem,
  uniqueName,
  type Word,
  wordsOf,
} from './matching'

const FIELDS: Field[] = [
  { name: 'order_id', required: true, choices: null },
  { name: 'channel', required: true, choices: ['dine_in', 'pickup', 'delivery'] },
  { name: 'payment_method', required: false, choices: ['cash', 'credit_card'] },
]
const word = (text: string, count: number, unknown: Word['unknown']): Word => ({
  key: text.toLowerCase(),
  text,
  count,
  unknown,
})
const look = (columns: Record<string, Word[] | null>, matches: Look['matches'], ours = false): Look => ({
  error: null,
  sheets: [],
  rows: 1,
  fields: FIELDS,
  columns: Object.entries(columns).map(([name, words]) => ({ name, examples: [], words, holds: null })),
  matches,
  times: {},
  our_names: ours,
})
let id = 0
const entry = (name: string, from: Look | null): Entry => ({
  id: id++,
  file: { name } as File,
  name,
  sheet: null,
  look: from,
  error: '',
})
const theirs = (type: Word[]) =>
  look({ Check: null, Type: type }, { order_id: 'Check', channel: 'Type' })

test('files with our names and words need no matching', () => {
  const known = look({ order_id: null, channel: [word('pickup', 1, {})] }, { order_id: 'order_id', channel: 'channel' }, true)
  const groups = groupsOf([entry('a.csv', known)], {})
  expect(needsMatching(groups)).toBe(false)
  expect(openCount(groups, {})).toBe(0)
  const odd = look({ order_id: null, channel: [word('Courier', 1, { channel: null })] }, known.matches, true)
  expect(needsMatching(groupsOf([entry('a.csv', odd)], {}))).toBe(true)
})

test('files with the same columns are one group and their words are counted together', () => {
  const january = theirs([word('To Go', 2, { channel: 'pickup' })])
  const february = theirs([word('To Go', 3, { channel: 'pickup' }), word('Van', 1, { channel: null })])
  february.columns.reverse()
  const groups = groupsOf([entry('jan.csv', january), entry('feb.csv', february)], {})
  expect(groups.map((g) => g.names)).toEqual([['jan.csv', 'feb.csv']])
  expect(wordsOf(groups, 'channel').map((w) => [w.text, w.count])).toEqual([['To Go', 5], ['Van', 1]])
  expect(openCount(groups, {})).toBe(1)
  expect(openCount(groups, { channel: { van: 'delivery' } })).toBe(0)
})

test('a file with other columns has its own choice, but shares the words', () => {
  const a = theirs([word('Van', 1, { channel: null })])
  const b = look({ No: null, Kind: [word('Van', 4, { channel: null })] }, { channel: 'Kind' })
  const groups = groupsOf([entry('a.csv', a), entry('b.csv', b)], {})
  expect(groups).toHaveLength(2)
  expect(openCount(groups, {})).toBe(2) // the order number of b, and what Van means
})

test('one column cannot be two things, and a column with many words is no channel', () => {
  const file = theirs([])
  const twice = { columns: { order_id: 'Check', channel: 'Check' }, every: {}, times: {}, next_day: false }
  const [group] = groupsOf([entry('a.csv', file)], { [groupKey(file)]: twice })
  expect(columnProblem(group!, FIELDS[0]!)).toBe('Also chosen for Channel.')
  const [many] = groupsOf([entry('a.csv', file)], {
    [groupKey(file)]: { columns: { channel: 'Check' }, every: {}, times: {}, next_day: false },
  })
  expect(columnProblem(many!, FIELDS[1]!)).toContain('Too many different words')
  expect(columnProblem(many!, FIELDS[0]!)).toBe('')
})

test('the request holds every file once, with its choices and the words in use', () => {
  const orders = theirs([word('Van', 1, { channel: null })])
  orders.columns.push({ name: 'Paid', examples: [], holds: null, words: [word('Barter', 1, { payment_method: null })] })
  const choice = firstChoice(orders)
  choice.columns.payment_method = 'Paid'
  const boxes = { menu: [], orders: [entry('a.csv', orders)], order_lines: [] }
  const groups = { menu: [], orders: groupsOf(boxes.orders, { [groupKey(orders)]: choice }), order_lines: [] }
  const words = { channel: { van: 'delivery', old: 'pickup' }, payment_method: { barter: '' } }
  expect(howToRead(boxes, groups, words).how).toEqual({
    names: ['a.csv'],
    menu: [],
    orders: [
      {
        file: 0,
        sheet: null,
        columns: { order_id: 'Check', channel: 'Type', payment_method: 'Paid' },
        every: {},
        times: {},
        next_day: false,
      },
    ],
    order_lines: [],
    words: { channel: { van: 'delivery' }, payment_method: { barter: '' } },
  })
  choice.every.channel = 'pickup'
  const [source] = howToRead(boxes, groups, words).how.orders
  expect(source).toMatchObject({ every: { channel: 'pickup' } })
  expect(source!.columns).not.toHaveProperty('channel')
})

test('a workbook is sent once for all its sheets', () => {
  const file = { name: 'pos.xlsx' } as File
  const book = { file, name: 'pos.xlsx (2)', sheets: [] }
  const sheet = (name: string): Entry => ({ ...entry(sheetName(book, name), theirs([])), file, sheet: name })
  const boxes = { menu: [], orders: [sheet('Jan'), sheet('Feb')], order_lines: [entry('l.csv', theirs([]))] }
  const groups = { menu: [], orders: groupsOf(boxes.orders, {}), order_lines: groupsOf(boxes.order_lines, {}) }
  const { files, how } = howToRead(boxes, groups, {})
  expect(files).toHaveLength(2)
  expect(how.names).toEqual(['pos.xlsx (2)', 'l.csv'])
  expect(how.orders.map((s) => [s.file, s.sheet])).toEqual([[0, 'Jan'], [0, 'Feb']])
  expect(how.order_lines[0]).toMatchObject({ file: 1, sheet: null })
})

test('sheets nobody can place are open', () => {
  const sheets = [
    { name: 'Checks', rows: 2, kind: 'orders' as const },
    { name: 'Notes', rows: 1, kind: 'none' as const },
    { name: 'Summary', rows: 1, kind: null },
  ]
  expect(openSheets({ file: {} as File, name: 'pos.xlsx', sheets })).toBe(1)
})

test('two files with one name get two names', () => {
  expect(uniqueName('a.csv', [])).toBe('a.csv')
  expect(uniqueName('a.csv', ['a.csv', 'a.csv (2)'])).toBe('a.csv (3)')
})

const MOMENTS: Field[] = [
  { name: 'opened_at', required: true, choices: null },
  { name: 'closed_at', required: false, choices: null },
]
function moments(columns: Record<string, Look['columns'][0]['holds']>, choice: Partial<Choice>) {
  const from: Look = {
    ...look({}, {}),
    fields: MOMENTS,
    columns: Object.entries(columns).map(([name, holds]) => ({ name, holds, examples: [], words: null })),
  }
  const full = { columns: {}, every: {}, times: {}, next_day: false, ...choice }
  const boxes = { menu: [], orders: [entry('o.csv', from)], order_lines: [] }
  const groups = { menu: [], orders: groupsOf(boxes.orders, { [groupKey(from)]: full }), order_lines: [] }
  return { group: groups.orders[0]!, how: () => howToRead(boxes, groups, {}).how.orders[0]! }
}

test('a day needs its time, but 00:00 can be meant', () => {
  const columns = { opened_at: 'Day' }
  expect(timeProblem(moments({ Day: 'date' }, { columns }).group, 'opened_at')).toBe('')
  expect(timeProblem(moments({ Day: 'midnight' }, { columns }).group, 'opened_at')).toBe(null)
  expect(timeProblem(moments({ Day: null }, { columns }).group, 'opened_at')).toBe(null)
  const { group } = moments({ Day: 'time' }, { columns })
  expect(columnProblem(group, MOMENTS[0]!)).toContain('only times')
})

test('one day can be that of opening and of closing', () => {
  const file = { Day: 'date', From: 'time', To: 'time' } as const
  const columns = { opened_at: 'Day', closed_at: 'Day' }
  const { group, how } = moments(file, { columns, times: { opened_at: 'From', closed_at: 'To' }, next_day: true })
  expect(closesSameDay(group)).toBe(true)
  expect(openCount([group], {})).toBe(0)
  expect(how()).toMatchObject({ times: { opened_at: 'From', closed_at: 'To' }, next_day: true })
  const same = moments(file, { columns, times: { opened_at: 'From', closed_at: 'From' } }).group
  expect(timeProblem(same, 'closed_at')).toBe('Also chosen as the time of Opened at.')
  expect(openCount([moments(file, { columns, times: { opened_at: 'From' } }).group], {})).toBe(1)
})

test('a time that is no longer needed is not sent', () => {
  const { how } = moments(
    { Moment: null, From: 'time' },
    { columns: { opened_at: 'Moment' }, times: { opened_at: 'From' }, next_day: true },
  )
  expect(how()).toMatchObject({ times: {}, next_day: false })
})
