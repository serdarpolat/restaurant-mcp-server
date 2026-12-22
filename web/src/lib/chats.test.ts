import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ask, byAge, type Chat, chatOf, chats, create, load, removeAll } from './chats'

/** A browser's storage: entries are its own keys. */
function storage(limit = Infinity) {
  const box = Object.create({
    getItem: (key: string) => box[key] ?? null,
    removeItem: (key: string) => delete box[key],
    setItem(key: string, value: string) {
      const others = Object.keys(box).filter((k) => k !== key)
      if (others.length >= limit) throw new Error('QuotaExceededError')
      box[key] = value
    },
  }) as Record<string, string>
  return box
}
const stream = (...events: object[]) =>
  new Response(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(''))

let box: Record<string, string>
beforeEach(() => vi.stubGlobal('localStorage', (box = storage())))
afterEach(() => {
  removeAll()
  vi.unstubAllGlobals()
})

test('an answered chat is stored and read again', async () => {
  vi.stubGlobal('fetch', async () =>
    stream({ type: 'start', conversation_id: 'c1' }, { type: 'text', text: 'Tea.' }, { type: 'done' }),
  )
  const chat = create('What sold best?')
  expect(await ask(chat, 'What sold best?')).toBe(true)
  const saved = { ...box }
  removeAll()
  expect(Object.keys(box)).toHaveLength(0)
  Object.assign(box, saved)
  load()
  expect(chatOf(chat.id)).toMatchObject({ title: 'What sold best?', conversationId: 'c1' })
  expect(chatOf(chat.id)!.turns[0]!.parts).toEqual([{ kind: 'text', text: 'Tea.', open: false }])
})

test('a chat the server forgot is closed, without the unasked question', async () => {
  vi.stubGlobal('fetch', async () =>
    Response.json(
      { detail: 'This chat is no longer in memory. Start a new one.' },
      { status: 404 },
    ),
  )
  const chat = create('Old')
  chat.conversationId = 'gone'
  expect(await ask(chat, 'And now?')).toBe(false)
  expect(chat).toMatchObject({ closed: true, turns: [] })
})

test('an answer cut off by closing the page says so', () => {
  const chat = { id: 'x', title: 'x', updated: 1, conversationId: null, closed: false }
  const turns = [{ question: 'x', parts: [], running: true, error: null }]
  box['restaurant-chat:x'] = JSON.stringify({ ...chat, turns })
  box['restaurant-chat:broken'] = '{'
  load()
  expect(chats.value).toHaveLength(1)
  expect(chatOf('x')!.turns[0]).toMatchObject({ running: false, error: expect.any(String) })
})

test('the oldest chat makes room when the storage is full', async () => {
  vi.stubGlobal('localStorage', (box = storage(2)))
  vi.stubGlobal('fetch', async () => stream({ type: 'done' }))
  const made = ['a', 'b', 'c'].map(create)
  for (const [age, chat] of made.entries()) {
    await ask(chat, 'x')
    chat.updated = age
  }
  expect(chatOf(made[0]!.id)).toBeUndefined()
  expect(Object.keys(box)).toHaveLength(2)
})

test('chats are grouped by day', () => {
  const now = new Date(2026, 11, 22, 9)
  const at = (day: number) => ({ updated: +new Date(2026, 11, day, 23) }) as Chat
  const titles = byAge([at(22), at(21), at(16), at(2)], now).map((group) => group.title)
  expect(titles).toEqual(['Today', 'Yesterday', 'Last 7 days', 'Older'])
})
