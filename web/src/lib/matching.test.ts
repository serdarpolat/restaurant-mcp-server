import { expect, test } from 'vitest'
import {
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
  rows: 1,
  fields: FIELDS,
  columns: Object.entries(columns).map(([name, words]) => ({ name, examples: [], words })),
  matches,
  our_names: ours,
})
let id = 0
const entry = (name: string, from: Look | null): Entry => ({
  id: id++,
  file: { name } as File,
  name,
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
  const twice = { columns: { order_id: 'Check', channel: 'Check' }, every: {} }
  const [group] = groupsOf([entry('a.csv', file)], { [groupKey(file)]: twice })
  expect(columnProblem(group!, FIELDS[0]!)).toBe('Also chosen for Channel.')
  const [many] = groupsOf([entry('a.csv', file)], {
    [groupKey(file)]: { columns: { channel: 'Check' }, every: {} },
  })
  expect(columnProblem(many!, FIELDS[1]!)).toContain('Too many different words')
  expect(columnProblem(many!, FIELDS[0]!)).toBe('')
})

test('the request holds every file once, with its choices and the words in use', () => {
  const orders = theirs([word('Van', 1, { channel: null })])
  orders.columns.push({ name: 'Paid', examples: [], words: [word('Barter', 1, { payment_method: null })] })
  const choice = firstChoice(orders)
  choice.columns.payment_method = 'Paid'
  const boxes = { menu: [], orders: [entry('a.csv', orders)], order_lines: [] }
  const groups = { menu: [], orders: groupsOf(boxes.orders, { [groupKey(orders)]: choice }), order_lines: [] }
  const words = { channel: { van: 'delivery', old: 'pickup' }, payment_method: { barter: '' } }
  expect(howToRead(boxes, groups, words).how).toEqual({
    names: ['a.csv'],
    menu: [],
    orders: [{ file: 0, columns: { order_id: 'Check', channel: 'Type', payment_method: 'Paid' }, every: {} }],
    order_lines: [],
    words: { channel: { van: 'delivery' }, payment_method: { barter: '' } },
  })
  choice.every.channel = 'pickup'
  const [source] = howToRead(boxes, groups, words).how.orders
  expect(source).toMatchObject({ every: { channel: 'pickup' } })
  expect(source!.columns).not.toHaveProperty('channel')
})

test('two files with one name get two names', () => {
  expect(uniqueName('a.csv', [])).toBe('a.csv')
  expect(uniqueName('a.csv', ['a.csv', 'a.csv (2)'])).toBe('a.csv (3)')
})
