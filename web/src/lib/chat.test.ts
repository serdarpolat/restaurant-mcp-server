import { expect, test } from 'vitest'
import { applyEvent, type ChatEvent, endTurn, newTurn, readEvents } from './chat'
import { localDate } from './data'
import { renderMarkdown } from './markdown'
import { toSections } from './results'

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
