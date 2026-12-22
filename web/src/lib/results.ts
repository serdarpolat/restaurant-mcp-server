/** Turns a tool's JSON result into tables a person can read. */

export type Row = Record<string, unknown>
export type Section = { title: string; facts: [string, unknown][]; columns: string[]; rows: Row[] }

export const isRow = (value: unknown): value is Row =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/** A number, also as the server writes it: "1,694,525.25". */
export function toNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value !== 'string' || !/^-?(\d+|\d{1,3}(,\d{3})+)(\.\d+)?$/.test(value)) return null
  return Number(value.replaceAll(',', ''))
}

export function humanize(key: string): string {
  const text = key.replaceAll('_', ' ').replace(/ pct$/, ' %')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function toSections(value: unknown, title = ''): Section[] {
  if (Array.isArray(value) && value.length > 0 && value.every(isRow)) {
    const columns = [...new Set(value.flatMap((row) => Object.keys(row)))]
    return [{ title, facts: [], columns, rows: value }]
  }
  if (!isRow(value)) return [{ title, facts: [['Result', value]], columns: [], rows: [] }]

  const facts: [string, unknown][] = []
  const nested: Section[] = []
  for (const [key, item] of Object.entries(value)) {
    const table = Array.isArray(item) && item.length > 0 && item.every(isRow)
    if (table || (isRow(item) && Object.keys(item).length > 0))
      nested.push(...toSections(item, title ? `${title}, ${humanize(key)}` : humanize(key)))
    else facts.push([humanize(key), item])
  }
  return [...(facts.length ? [{ title, facts, columns: [], rows: [] }] : []), ...nested]
}

export function show(value: unknown): string {
  if (value === null || value === undefined || value === '') return '–'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value))
    return value.length ? value.map((v) => (isRow(v) ? JSON.stringify(v) : show(v))).join(', ') : '–'
  return isRow(value) ? JSON.stringify(value) : String(value)
}

export function parseResult(text: string): Section[] | null {
  try {
    return toSections(JSON.parse(text))
  } catch {
    return null
  }
}
