/** The chat's state and the event stream that fills it. Events are defined in pos_web/agent.py. */

export type ToolPart = {
  kind: 'tool'
  id: string
  name: string
  args: Record<string, unknown>
  state: 'running' | 'done' | 'failed' | 'stopped'
  result: string
}
export type ApprovalPart = {
  kind: 'approval'
  id: string
  message: string
  /** unknown: approved, but the answer broke off before the server confirmed it */
  state: 'waiting' | 'approved' | 'declined' | 'stopped' | 'unknown'
  /** The button the user clicked, until the server confirms it. */
  sent?: boolean
}
export type TextPart = { kind: 'text'; text: string; open: boolean }
export type Part = TextPart | ToolPart | ApprovalPart

export type Turn = {
  question: string
  parts: Part[]
  running: boolean
  error: string | null
}

export type ChatEvent =
  | { type: 'start'; conversation_id: string }
  | { type: 'text'; text: string } // the whole text of the current step so far
  | { type: 'step' } // the step's text is complete, its tools follow
  | { type: 'tool_start'; id: string; name: string; args: Record<string, unknown> }
  | { type: 'tool_end'; id: string; error: boolean; result: string }
  | { type: 'approval'; id: string; message: string }
  | { type: 'approval_end'; id: string; approved: boolean }
  | { type: 'error'; message: string }
  | { type: 'done' }

export function newTurn(question: string): Turn {
  return { question, parts: [], running: true, error: null }
}

export function applyEvent(turn: Turn, event: ChatEvent): void {
  const last = turn.parts.at(-1)
  switch (event.type) {
    case 'text':
      if (last?.kind === 'text' && last.open) last.text = event.text
      else turn.parts.push({ kind: 'text', text: event.text, open: true })
      break
    case 'step':
      if (last?.kind === 'text') last.open = false
      break
    case 'tool_start':
      turn.parts.push({
        kind: 'tool',
        id: event.id,
        name: event.name,
        args: event.args,
        state: 'running',
        result: '',
      })
      break
    case 'tool_end':
      for (const part of turn.parts)
        if (part.kind === 'tool' && part.id === event.id) {
          part.state = event.error ? 'failed' : 'done'
          part.result = event.result
        }
      break
    case 'approval':
      turn.parts.push({ kind: 'approval', id: event.id, message: event.message, state: 'waiting' })
      break
    case 'approval_end':
      for (const part of turn.parts)
        if (part.kind === 'approval' && part.id === event.id)
          part.state = event.approved ? 'approved' : 'declined'
      break
    case 'error':
      turn.error = event.message
      break
    case 'done':
      endTurn(turn)
      break
  }
}

/** Nothing more will come: also when the user stopped it or the connection broke. */
export function endTurn(turn: Turn): void {
  turn.running = false
  for (const part of turn.parts) {
    if (part.kind === 'text') part.open = false
    else if (part.kind === 'approval' && part.state === 'waiting' && part.sent !== undefined)
      part.state = part.sent ? 'unknown' : 'declined'
    else if (part.state === 'running' || part.state === 'waiting') part.state = 'stopped'
  }
}

const ASKS_FIRST = ['cancel_order', 'void_order_item', 'pay_order', 'record_stock_purchase']
const SAVES_AT_ONCE = ['create_order', 'add_items_to_order']

/** Did this turn change the restaurant's data in a way that asking again would repeat?
 * maybe: it broke off while an action was running. */
export function changedData(turn: Turn): 'no' | 'maybe' | 'yes' {
  let found: 'no' | 'maybe' = 'no'
  for (const [index, part] of turn.parts.entries()) {
    if (part.kind !== 'tool' || part.state === 'failed') continue
    if (ASKS_FIRST.includes(part.name)) {
      // The tools of a turn run one after the other: the next approval is this tool's.
      const next = turn.parts.slice(index + 1).find((other) => other.kind !== 'text')
      if (next?.kind !== 'approval' || !['approved', 'unknown'].includes(next.state)) continue
    } else if (!SAVES_AT_ONCE.includes(part.name) || part.result.includes('ASK_USER')) continue
    if (part.state === 'done') return 'yes'
    found = 'maybe'
  }
  return found
}

/** Events of a `text/event-stream` body, however the network cuts it. */
export async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<ChatEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) return
    buffer += decoder.decode(value, { stream: true })
    const events = buffer.split('\n\n')
    buffer = events.pop() ?? ''
    for (const event of events)
      if (event.startsWith('data: ')) yield JSON.parse(event.slice(6)) as ChatEvent
  }
}

export async function errorOf(response: Response): Promise<string> {
  const body = await response.json().catch(() => null)
  return typeof body?.detail === 'string'
    ? body.detail
    : `The chat server answered ${response.status}.`
}
