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
  state: 'waiting' | 'approved' | 'declined' | 'stopped'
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
    else if (part.state === 'running' || part.state === 'waiting') part.state = 'stopped'
  }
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
