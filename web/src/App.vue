<script setup lang="ts">
import { ArrowUp, Plus, RotateCw, Square } from '@lucide/vue'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import ChatTurn from '@/components/ChatTurn.vue'
import QuestionBoard from '@/components/QuestionBoard.vue'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { applyEvent, endTurn, errorOf, newTurn, readEvents, type Turn } from '@/lib/chat'

type Models = { url: string; models: string[]; default: string | null; error: string | null }

const MODEL_KEY = 'restaurant-chat-model'
const turns = ref<Turn[]>([])
const draft = ref('')
const conversationId = ref<string | null>(null)
const server = ref<Models | null>(null)
const model = ref('')
const input = ref<HTMLTextAreaElement>()
const scroller = ref<HTMLElement>()
let request: AbortController | null = null

const running = computed(() => turns.value.at(-1)?.running ?? false)
const canAsk = computed(() => !running.value && model.value !== '')

async function loadModels() {
  server.value = null
  try {
    const response = await fetch('/api/models')
    if (!response.ok) throw new Error(await errorOf(response))
    server.value = (await response.json()) as Models
  } catch {
    const error = 'The chat server cannot be reached. Start it with: restaurant-pos-web'
    server.value = { url: '', models: [], default: null, error }
  }
  const saved = localStorage.getItem(MODEL_KEY)
  const { models, default: fallback } = server.value
  model.value = saved && models.includes(saved) ? saved : (fallback ?? '')
}

function chooseModel(name: unknown) {
  model.value = String(name)
  localStorage.setItem(MODEL_KEY, model.value)
}

async function ask(question: string) {
  const message = question.trim()
  if (!message || !canAsk.value) return
  turns.value.push(newTurn(message))
  const turn = turns.value.at(-1)!
  draft.value = ''
  follow = true
  const abort = (request = new AbortController())
  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, model: model.value, conversation_id: conversationId.value }),
      signal: abort.signal,
    })
    if (!response.ok || !response.body) throw new Error(await errorOf(response))
    for await (const event of readEvents(response.body)) {
      if (abort.signal.aborted) break
      if (event.type === 'start') conversationId.value = event.conversation_id
      else applyEvent(turn, event)
    }
    if (turn.running) turn.error = 'The connection to the chat server was lost.'
  } catch (error) {
    if (abort.signal.aborted) turn.error = 'You stopped this answer.'
    else turn.error = error instanceof Error ? error.message : String(error)
  } finally {
    endTurn(turn)
  }
}

function newChat() {
  request?.abort()
  turns.value = []
  conversationId.value = null
  void nextTick(() => input.value?.focus())
}

function onKey(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void ask(draft.value)
}

// Follow the answer as it grows, unless the user scrolled up to read.
let follow = true
function onScroll() {
  const el = scroller.value!
  follow = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
watch(
  turns,
  async () => {
    if (!follow) return
    await nextTick()
    scroller.value?.scrollTo({ top: scroller.value.scrollHeight })
  },
  { deep: true },
)

onMounted(() => {
  void loadModels()
  input.value?.focus()
})
</script>

<template>
  <div class="flex h-dvh flex-col">
    <header class="flex flex-wrap items-center gap-x-4 gap-y-2 border-b px-4 py-2.5 sm:px-6">
      <p class="mr-auto text-lg font-bold">Restaurant chat</p>
      <Select v-if="server?.models.length" :model-value="model" @update:model-value="chooseModel">
        <SelectTrigger aria-label="Model" class="order-last w-full sm:order-none sm:w-auto sm:max-w-64" size="sm">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem v-for="name in server.models" :key="name" :value="name">{{ name }}</SelectItem>
        </SelectContent>
      </Select>
      <Button v-if="turns.length" variant="outline" size="sm" @click="newChat">
        <Plus aria-hidden="true" /> New chat
      </Button>
    </header>

    <main ref="scroller" class="flex-1 overflow-y-auto [scrollbar-gutter:stable]" @scroll="onScroll">
      <div class="mx-auto max-w-3xl px-4 py-8 sm:px-6 sm:py-12">
        <div
          v-if="server && !server.models.length"
          class="mb-10 rounded-md border border-destructive p-4"
          role="alert"
        >
          <p class="font-semibold">No model to talk to</p>
          <p class="mt-1">
            {{ server.error ?? `The model server at ${server.url} has no chat model.` }}
          </p>
          <p v-if="server.url" class="mt-1 text-muted-foreground">
            In LM Studio, download a model, load it with a context length of 32,768 and start the
            server.
          </p>
          <Button class="mt-3" variant="outline" size="sm" @click="loadModels">
            <RotateCw aria-hidden="true" /> Check again
          </Button>
        </div>
        <QuestionBoard v-if="!turns.length" :disabled="!canAsk" @ask="ask" />
        <div v-else class="space-y-10">
          <ChatTurn v-for="(turn, index) in turns" :key="index" :turn="turn" />
        </div>
      </div>
    </main>

    <form class="overflow-y-auto border-t bg-muted [scrollbar-gutter:stable]" @submit.prevent="ask(draft)">
      <div class="mx-auto flex max-w-3xl items-end gap-2 px-4 py-3 sm:px-6">
        <textarea
          ref="input"
          v-model="draft"
          rows="1"
          maxlength="8000"
          aria-label="Your question"
          placeholder="Ask about the restaurant"
          class="field-sizing-content max-h-48 min-h-11 flex-1 resize-none rounded-md border border-input bg-background px-3.5 py-2.5 placeholder:text-muted-foreground"
          @keydown="onKey"
        />
        <Button v-if="running" type="button" class="size-11" aria-label="Stop" @click="request?.abort()">
          <Square aria-hidden="true" />
        </Button>
        <Button
          v-else
          type="submit"
          class="size-11"
          aria-label="Send"
          :disabled="!canAsk || !draft.trim()"
        >
          <ArrowUp aria-hidden="true" />
        </Button>
      </div>
    </form>
  </div>
</template>
