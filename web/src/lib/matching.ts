/** Matching the columns and words of the restaurant's files with ours. The server proposes,
 * the owner decides, and what is still open is counted here. */
import type { FileKind } from './data'

export type Field = { name: string; required: boolean; choices: string[] | null }
/** `unknown`: our columns that do not know the word, and what it probably means there. */
export type Word = {
  key: string
  text: string
  count: number
  unknown: Record<string, string | null>
}
export type Column = {
  name: string
  examples: string[]
  words: Word[] | null
  /** Only days, only days written with 00:00, only times; null for anything else. */
  holds: 'date' | 'midnight' | 'time' | null
}
/** `kind`: what the sheet probably holds, 'none' for nothing, null if that is unclear. */
export type Sheet = { name: string; rows: number; kind: SheetKind | null }
export type SheetKind = FileKind | 'none'
export type Look = {
  error: string | null
  /** Several sheets: each is looked at on its own, and nothing else is filled in here. */
  sheets: Sheet[]
  rows: number
  fields: Field[]
  columns: Column[]
  matches: Record<string, string>
  times: Record<string, string>
  our_names: boolean
}

/** Our column -> the file's column, or -> one value for all rows. */
export type Choice = {
  columns: Record<string, string>
  every: Record<string, string>
  /** opened_at or closed_at -> the column with the time, when `columns` has only the day. */
  times: Record<string, string>
  /** An order that closed before it was opened closed on the next day. */
  next_day: boolean
}
/** Our column -> the word -> our value; '' leaves the cell empty. */
export type Words = Record<string, Record<string, string>>

export type Entry = {
  id: number
  file: File
  name: string
  sheet: string | null // of a workbook with several
  look: Look | null
  error: string
}
/** A file with several sheets, each for one of the boxes. */
export type Workbook = { file: File; name: string; sheets: Sheet[] }
/** Files of one box with the same columns: they are matched together. */
export type Group = { key: string; names: string[]; look: Look; choice: Choice }

type Source = Choice & { file: number; sheet: string | null }
export type How = Record<FileKind, Source[]> & { names: string[]; words: Words }

const LABELS: Record<string, [label: string, hint?: string]> = {
  item: ['Item', 'Its name, the same in the menu and the order lines'],
  category: ['Category'],
  price: ['Price', 'What the item costs now'],
  active: ['Active', 'Whether it is still sold: yes or no'],
  order_id: ['Order number', 'The same in the orders and the order lines'],
  opened_at: ['Opened at', 'Date and time'],
  channel: ['Channel', 'Dine in, pickup or delivery'],
  status: ['Status', 'Paid or cancelled'],
  closed_at: ['Closed at', 'Date and time'],
  table: ['Table'],
  staff: ['Staff', 'Who took the order'],
  customer: ['Customer', 'A name or number'],
  payment_method: ['Payment method', 'Cash, card, meal voucher…'],
  source: ['Source', 'In store, phone, website, an app…'],
  discount: ['Discount', 'An amount, not a percentage'],
  discount_reason: ['Discount reason'],
  tip: ['Tip'],
  guest_count: ['Guests', 'How many people'],
  total: ['Total', 'Only compared with the order lines'],
  quantity: ['Quantity', 'Whole numbers'],
  unit_price: ['Unit price', 'For one, not for the whole line'],
  options: ['Options', 'Extras and changes'],
  voided: ['Voided', 'Whether the line was taken back: yes or no'],
  void_reason: ['Void reason'],
}
export const labelOf = (field: string) => LABELS[field]?.[0] ?? field
export const hintOf = (field: string) => LABELS[field]?.[1] ?? ''

/** dine_in -> Dine in */
export const valueLabel = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ')

const bookName = (entry: Entry) => entry.name.slice(0, -` › ${entry.sheet}`.length)
export const sheetName = (book: Workbook, sheet: string) => `${book.name} › ${sheet}`
/** How many sheets of the workbook are waiting for a choice. */
export const openSheets = (book: Workbook) => book.sheets.filter((s) => s.kind === null).length
/** Dropping a workbook on a second box adds nothing: all of it is here. */
export const sameFile = (a: File, b: File) =>
  a.name === b.name && a.size === b.size && a.lastModified === b.lastModified

/** A name nobody else in the box has. */
export function uniqueName(name: string, taken: string[]): string {
  let unique = name
  for (let n = 2; taken.includes(unique); n++) unique = `${name} (${n})`
  return unique
}

export const groupKey = (look: Look) => JSON.stringify(look.columns.map((c) => c.name).sort())
export const firstChoice = (look: Look): Choice => ({
  columns: { ...look.matches },
  every: {},
  times: { ...look.times },
  next_day: false,
})

function addWords(all: Map<string, Word>, words: Word[]) {
  for (const word of words) {
    const known = all.get(word.key)
    all.set(word.key, known ? { ...known, count: known.count + word.count } : word)
  }
}

/** The files of a box by their columns. Examples are the first file's, words are everyone's. */
export function groupsOf(entries: Entry[], choices: Record<string, Choice>): Group[] {
  const looks = new Map<string, { names: string[]; looks: Look[] }>()
  for (const { look, name } of entries) {
    if (!look || look.error) continue
    const key = groupKey(look)
    const group = looks.get(key) ?? { names: [], looks: [] }
    group.names.push(name)
    group.looks.push(look)
    looks.set(key, group)
  }
  return [...looks].map(([key, group]) => {
    const [first] = group.looks as [Look]
    const columns = first.columns.map((column) => {
      const same = group.looks.map((look) => look.columns.find((c) => c.name === column.name)!)
      const words = new Map<string, Word>()
      for (const { words: some } of same) if (some) addWords(words, some)
      const held = new Set(same.map((c) => c.holds))
      return { ...column, holds: held.size === 1 ? column.holds : null, words: same.some((c) => !c.words) ? null : [...words.values()] }
    })
    return { key, names: group.names, look: { ...first, columns }, choice: choices[key] ?? firstChoice(first) }
  })
}

const columnOf = (group: Group, field: string) =>
  group.look.columns.find((c) => c.name === group.choice.columns[field])

/** The words of one of our columns that need a meaning, from all files of the box. */
export function wordsOf(groups: Group[], field: string): Word[] {
  const words = new Map<string, Word>()
  for (const group of groups)
    addWords(words, columnOf(group, field)?.words?.filter((w) => field in w.unknown) ?? [])
  return [...words.values()].sort((a, b) => b.count - a.count)
}

/** What a word means: the owner's choice, else the proposal. null: still open. */
export const meaningOf = (word: Word, field: string, words: Words): string | null =>
  words[field]?.[word.key] ?? word.unknown[field] ?? null

/** The closing time is on the day of opening: the file has one column for both days. */
export const closesSameDay = ({ choice: { columns } }: Group) =>
  !!columns.closed_at && columns.closed_at === columns.opened_at

/** Whether a field takes a second column, for the time. */
export function takesTime(group: Group, field: string): boolean {
  if (field === 'closed_at' && closesSameDay(group)) return true
  if (field !== 'opened_at' && field !== 'closed_at') return false
  return ['date', 'midnight'].includes(columnOf(group, field)?.holds ?? '')
}

/** What else a column of the file is used for, or ''. */
function otherUse(group: Group, theirs: string, field: string, asTime: boolean): string {
  const { columns, times } = group.choice
  const day = (c: string) => c === 'opened_at' || c === 'closed_at'
  const other = Object.keys(columns).find(
    (c) => columns[c] === theirs && (asTime || c !== field) && !(!asTime && day(c) && day(field)),
  )
  if (other) return `Also chosen for ${labelOf(other)}.`
  const time = Object.keys(times).find(
    (c) => times[c] === theirs && takesTime(group, c) && (!asTime || c !== field),
  )
  return time ? `Also chosen as the time of ${labelOf(time)}.` : ''
}

/** Like columnProblem, for the column with the time. */
export function timeProblem(group: Group, field: string): string | null {
  if (!takesTime(group, field)) return null
  const theirs = group.choice.times[field]
  if (theirs) return otherUse(group, theirs, field, true) || null
  // 00:00 can be meant; a day alone, or that of opening, cannot.
  const optional = columnOf(group, field)?.holds === 'midnight' && !(field === 'closed_at' && closesSameDay(group))
  return optional ? null : ''
}

/** What is wrong with the column chosen for a field; '' if none is chosen yet, null if all is well. */
export function columnProblem(group: Group, field: Field): string | null {
  const { columns, every } = group.choice
  if (every[field.name]) return null
  const theirs = columns[field.name]
  if (!theirs) return field.required ? '' : null
  const other = otherUse(group, theirs, field.name, false)
  if (other) return other
  if (['opened_at', 'closed_at'].includes(field.name) && columnOf(group, field.name)?.holds === 'time')
    return 'This column has only times. Choose the one with the date here; then you can add the time.'
  if (field.choices && !columnOf(group, field.name)?.words)
    return `Too many different words. It takes only: ${field.choices.map(valueLabel).join(', ')}.`
  return null
}

const openWords = (groups: Group[], field: string, words: Words) =>
  wordsOf(groups, field).filter((w) => meaningOf(w, field, words) === null).length

/** How many choices are still open, in all fields or only the optional ones. */
export function openCount(groups: Group[], words: Words, optionalOnly = false): number {
  const fields = (groups[0]?.look.fields ?? []).filter((f) => !optionalOnly || !f.required)
  return fields.reduce(
    (sum, field) =>
      sum +
      groups.filter((group) => columnProblem(group, field) !== null).length +
      groups.filter((group) => timeProblem(group, field.name) !== null).length +
      (field.choices ? openWords(groups, field.name, words) : 0),
    0,
  )
}

/** Files with our names and words need no matching. */
export const needsMatching = (groups: Group[]) =>
  groups.some(
    (g) =>
      !g.look.our_names ||
      openCount([g], {}) > 0 ||
      g.look.fields.some((f) => f.choices && wordsOf([g], f.name).length),
  )

/** The request for all files, without their contents. */
export function howToRead(
  boxes: Record<FileKind, Entry[]>,
  groups: Record<FileKind, Group[]>,
  words: Words,
): { files: File[]; how: How } {
  const files: File[] = []
  const how: How = { names: [], menu: [], orders: [], order_lines: [], words: {} }
  for (const kind of ['menu', 'orders', 'order_lines'] as const) {
    for (const entry of boxes[kind]) {
      const group = groups[kind].find((g) => g.names.includes(entry.name))
      if (!group) continue
      const { columns, every, times, next_day } = group.choice
      // A workbook is sent once, whatever number of its sheets is used.
      if (!files.includes(entry.file)) {
        files.push(entry.file)
        how.names.push(entry.sheet === null ? entry.name : bookName(entry))
      }
      how[kind].push({
        file: files.indexOf(entry.file),
        sheet: entry.sheet,
        columns: Object.fromEntries(Object.entries(columns).filter(([c, v]) => v && !every[c])),
        every: Object.fromEntries(Object.entries(every).filter(([, v]) => v)),
        times: Object.fromEntries(Object.entries(times).filter(([c, v]) => v && takesTime(group, c))),
        next_day: next_day && closesSameDay(group),
      })
    }
    for (const field of groups[kind][0]?.look.fields ?? [])
      for (const word of field.choices ? wordsOf(groups[kind], field.name) : []) {
        const meaning = meaningOf(word, field.name, words)
        if (meaning !== null) (how.words[field.name] ??= {})[word.key] = meaning
      }
  }
  return { files, how }
}
