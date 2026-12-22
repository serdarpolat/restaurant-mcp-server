/** The chats, kept in this browser. Each has its own storage entry, so two open tabs do not
 * overwrite each other. The server remembers a chat only while it runs. */
import { computed, reactive, ref } from 'vue'
import {
  type ApprovalPart,
  applyEvent,
  endTurn,
  errorOf,
  newTurn,
  readEvents,
  type Turn,
} from './chat'
import { active } from './models'

export type Chat = {
  id: string
  title: string
  updated: number
  turns: Turn[]
  conversationId: string | null
  /** The server no longer knows it: it can be read, not continued. */
  closed: boolean
}

const PREFIX = 'restaurant-chat:'
const MAX_CHATS = 100
const byId = reactive(new Map<string, Chat>())
const requests = new Map<string, AbortController>()
/** Unsent questions, by chat; the new chat's is under ''. */
export const drafts = reactive<Record<string, string>>({})

export const chats = computed(() => [...byId.values()].sort((a, b) => b.updated - a.updated))
/** Set when the browser refuses to store: the chats work, but are gone with the page. */
export const notStored = ref(false)
export const chatOf = (id: string | null) => (id ? byId.get(id) : undefined)
export const isRunning = (chat?: Chat) => chat?.turns.at(-1)?.running ?? false

function read(text: string | null): Chat | null {
  try {
    const chat = JSON.parse(text ?? '') as Chat
    if (typeof chat.id !== 'string' || !Array.isArray(chat.turns) || !chat.turns.length) return null
    for (const turn of chat.turns)
      if (turn.running) {
        turn.error = 'The page was closed before this answer was complete.'
        endTurn(turn)
      }
    return chat
  } catch {
    return null
  }
}

export function load() {
  try {
    for (const key of Object.keys(localStorage)) {
      const chat = key.startsWith(PREFIX) ? read(localStorage.getItem(key)) : null
      if (chat) byId.set(chat.id, chat)
    }
  } catch {
    notStored.value = true
  }
}

/** Another tab changed a chat. */
export function onStorage(event: StorageEvent) {
  if (!event.key?.startsWith(PREFIX)) return
  const id = event.key.slice(PREFIX.length)
  if (requests.has(id)) return
  if (event.newValue === null) byId.delete(id)
  else {
    // An answer still running in the other tab is saved again when it ends.
    const chat = read(event.newValue)
    if (chat) byId.set(id, chat)
  }
}

function forget(id: string) {
  byId.delete(id)
  try {
    localStorage.removeItem(PREFIX + id)
  } catch {
    notStored.value = true
  }
}

function save(chat: Chat) {
  if (!byId.has(chat.id)) return // deleted while it was answering
  const old = chats.value.filter((other) => other.id !== chat.id && !requests.has(other.id))
  while (byId.size > MAX_CHATS && old.length) forget(old.pop()!.id)
  // Full storage: the oldest chats make room.
  while (true) {
    try {
      localStorage.setItem(PREFIX + chat.id, JSON.stringify(chat))
      notStored.value = false
      return
    } catch {
      const oldest = old.pop()
      if (!oldest) {
        notStored.value = true
        return
      }
      forget(oldest.id)
    }
  }
}

export function stop(id: string) {
  requests.get(id)?.abort()
}

export function remove(id: string) {
  stop(id)
  forget(id)
}

export function removeAll() {
  for (const id of [...byId.keys()]) remove(id)
}

/** A new chat for this question. The caller shows it, then asks. */
export function create(question: string): Chat {
  // Not randomUUID: it is missing on a plain http address other than localhost.
  const id = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
  byId.set(id, {
    id,
    title: question.replace(/\s+/g, ' ').slice(0, 120),
    updated: Date.now(),
    turns: [],
    conversationId: null,
    closed: false,
  })
  return byId.get(id)!
}

/** Asks and fills the answer in as it comes. False: the server no longer knows this chat and
 * the question was not asked. */
export async function ask(chat: Chat, message: string): Promise<boolean> {
  chat.turns.push(newTurn(message))
  chat.updated = Date.now()
  const turn = chat.turns.at(-1)!
  const abort = new AbortController()
  requests.set(chat.id, abort)
  save(chat)
  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, ...active.value, conversation_id: chat.conversationId }),
      signal: abort.signal,
    })
    if (response.status === 404 && chat.conversationId) {
      const detail = await errorOf(response)
      if (detail.includes('no longer in memory')) {
        chat.turns.pop()
        chat.closed = true
        return false
      }
      throw new Error(detail)
    }
    if (!response.ok || !response.body) throw new Error(await errorOf(response))
    for await (const event of readEvents(response.body)) {
      if (abort.signal.aborted) break
      if (event.type === 'start') chat.conversationId = event.conversation_id
      else applyEvent(turn, event)
      // Closing the page must not hide what was done. Text alone can be lost.
      if (event.type !== 'text') save(chat)
    }
    if (turn.running) turn.error = 'The connection to the chat server was lost.'
  } catch (error) {
    if (abort.signal.aborted) turn.error = 'You stopped this answer.'
    else if (error instanceof TypeError)
      turn.error = 'The chat server cannot be reached. Start it with: restaurant-pos-web'
    else turn.error = error instanceof Error ? error.message : String(error)
  } finally {
    endTurn(turn)
    requests.delete(chat.id)
    save(chat)
  }
  return true
}

/** Sends the user's click on an approval. Returns what went wrong, or ''. */
export async function answer(part: ApprovalPart, approve: boolean): Promise<string> {
  const chat = chats.value.find((c) => c.turns.at(-1)?.parts.some((p) => p === part))
  const note = (sent?: boolean) => {
    part.sent = sent
    if (chat) save(chat)
  }
  note(approve) // before it is sent: the page can be closed at any moment
  try {
    const response = await fetch(`/api/approvals/${part.id}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve }),
    })
    if (response.ok) return ''
    note()
    return await errorOf(response)
  } catch {
    note()
    return 'The chat server cannot be reached. Try again.'
  }
}

/** Chats by age, for the list. */
export function byAge(list: Chat[], now = new Date()): { title: string; chats: Chat[] }[] {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const daysAgo = (days: number) => new Date(midnight).setDate(midnight.getDate() - days)
  const groups = [
    { title: 'Today', since: daysAgo(0) },
    { title: 'Yesterday', since: daysAgo(1) },
    { title: 'Last 7 days', since: daysAgo(7) },
    { title: 'Older', since: -Infinity },
  ].map((group) => ({ ...group, chats: [] as Chat[] }))
  for (const chat of list) groups.find((group) => chat.updated >= group.since)!.chats.push(chat)
  return groups.filter((group) => group.chats.length)
}
