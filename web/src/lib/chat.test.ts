import { expect, test } from 'vitest'
import { applyEvent, changedData, type ChatEvent, endTurn, newTurn, readEvents } from './chat'
import { localDate } from './data'
import { renderMarkdown } from './markdown'
import { toSections } from './results'
import { toolDetail } from './tools'

test('a turn collects text, tools and approvals in order', () => {
  const turn = newTurn('Pay Hall 3')
  const events: ChatEvent[] = [
    { type: 'text', text: 'One' },
    { type: 'text', text: 'One moment' },
    { type: 'step' },
    { type: 'tool_start', id: 't', name: 'pay_order', args: {} },
    { type: 'approval', id: 'a', message: 'Pay?' },
    { type: 'approval_end', id: 'a', approved: true },
    { type: 'tool_end', id: 't', error: false, result: '{}' },
    { type: 'text', text: 'Paid.' },
    { type: 'done' },
  ]
  for (const event of events) applyEvent(turn, event)
  expect(turn.parts).toMatchObject([
    { kind: 'text', text: 'One moment' },
    { kind: 'tool', state: 'done' },
    { kind: 'approval', state: 'approved' },
    { kind: 'text', text: 'Paid.' },
  ])
  expect(turn.running).toBe(false)
})

test('stopping leaves nothing waiting', () => {
  const turn = newTurn('Pay')
  applyEvent(turn, { type: 'tool_start', id: 't', name: 'pay_order', args: {} })
  applyEvent(turn, { type: 'approval', id: 'a', message: 'Pay?' })
  endTurn(turn)
  expect(turn.parts).toMatchObject([{ state: 'stopped' }, { state: 'stopped' }])
})

test('a turn knows whether asking again would repeat an action', () => {
  const after = (...events: ChatEvent[]) => {
    const turn = newTurn('x')
    for (const event of events) applyEvent(turn, event)
    endTurn(turn)
    return changedData(turn)
  }
  const pay: ChatEvent = { type: 'tool_start', id: 't', name: 'pay_order', args: {} }
  const order: ChatEvent = { ...pay, name: 'create_order' }
  const ask: ChatEvent = { type: 'approval', id: 'a', message: 'Pay?' }
  const click = (approved: boolean): ChatEvent => ({ type: 'approval_end', id: 'a', approved })
  const end = (error: boolean, result = '{}'): ChatEvent => ({ type: 'tool_end', id: 't', error, result })

  expect(after({ ...pay, name: 'get_order' }, end(false))).toBe('no')
  expect(after(pay, ask)).toBe('no')
  expect(after(pay, ask, click(false), end(false))).toBe('no')
  expect(after(pay, ask, click(true), end(true))).toBe('no')
  expect(after(pay, ask, click(true))).toBe('maybe')
  expect(after(pay, ask, click(true), end(false))).toBe('yes')
  // orders are saved without an approval
  expect(after(order)).toBe('maybe')
  expect(after(order, end(false))).toBe('yes')
  expect(after(order, end(false, 'ASK_USER: Which table?'))).toBe('no')
})

test('numbers are shown with their names', () => {
  const pay = { user_message: 'x', table_name: 'Hall 1', method: 'credit_card' }
  expect(toolDetail({ ...pay, discount_percent: 10, discount_reason: 'loyalty', tip: 100 })).toBe(
    'Hall 1, credit card, discount 10%, loyalty, tip 100',
  )
  expect(toolDetail({ ...pay, discount_percent: 0, tip: 0 })).toBe('Hall 1, credit card')
  expect(toolDetail({ ingredient_id: 13, ingredient_name: 'Tomato', quantity: 10 })).toBe(
    'Tomato, quantity 10',
  )
  expect(toolDetail({ order_id: 9355 })).toBe('order 9355')
})

test('events survive being cut anywhere, also inside a character', async () => {
  const bytes = new TextEncoder().encode('data: {"type":"text","text":"Çay"}\n\ndata: {"type":"done"}\n\n')
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of bytes) controller.enqueue(new Uint8Array([byte]))
      controller.close()
    },
  })
  const events = []
  for await (const event of readEvents(body)) events.push(event)
  expect(events).toEqual([{ type: 'text', text: 'Çay' }, { type: 'done' }])
})

test('results become facts and tables', () => {
  const sections = toSections({ net_sales: '10.00', items: [{ name: 'Ayran' }, { name: 'Tea', n: 2 }] })
  expect(sections).toMatchObject([
    { facts: [['Net sales', '10.00']] },
    { title: 'Items', columns: ['name', 'n'], rows: [{ name: 'Ayran' }, { name: 'Tea' }] },
  ])
})

test('answers cannot load images or run HTML', () => {
  const html = renderMarkdown('![x](https://evil.example/?d=1) <img src=x onerror=alert(1)>')
  expect(html).not.toContain('<img')
})

test('data dates are the restaurant’s, not the browser’s', () => {
  expect(localDate('2026-12-22T00:30:00+03:00', true)).toBe('22 Dec 2026, 00:30')
})
