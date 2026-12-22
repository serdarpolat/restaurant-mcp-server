<script setup lang="ts">
import { ArrowDown, RotateCw } from '@lucide/vue'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import ChatTurn from '@/components/ChatTurn.vue'
import ComposerBox from '@/components/ComposerBox.vue'
import StarterQuestions from '@/components/StarterQuestions.vue'
import { Button } from '@/components/ui/button'
import { ask as send, chatOf, create, drafts, isRunning, stop } from '@/lib/chats'
import { localDate, status } from '@/lib/data'
import { active, problem, start } from '@/lib/models'

const props = defineProps<{ chatId: string | null }>()
const chat = computed(() => chatOf(props.chatId))
const key = props.chatId ?? ''
const draft = computed({ get: () => drafts[key] ?? '', set: (text) => (drafts[key] = text) })
const input = ref<InstanceType<typeof ComposerBox>>()
const scroller = ref<HTMLElement>()

const running = computed(() => isRunning(chat.value))
const canAsk = computed(() => !running.value && active.value !== null)

async function ask(question: string) {
  const message = question.trim()
  if (!message || !canAsk.value) return
  if (question === draft.value) draft.value = '' // not when it came from a button
  follow.value = true
  const open = chat.value && !chat.value.closed ? chat.value : null
  const target = open ?? create(message)
  const asked = send(target, message)
  if (!open) location.hash = `#chat/${target.id}`
  if (!(await asked)) drafts[target.id] = message
}

defineExpose({ ask, canAsk })

const orders = computed(
  () => status.value?.tables.find((table) => table.name === 'Orders')?.rows ?? 0,
)

/** The chat can only be read: the question goes to a new one. */
function moveOn() {
  drafts[''] = draft.value
  draft.value = ''
  location.hash = '#chat'
}

// Follow the answer as it grows, unless the user scrolled up to read.
const follow = ref(true)
function onScroll() {
  const el = scroller.value!
  follow.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
function toEnd() {
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight })
}
watch(
  () => chat.value?.turns,
  async () => {
    if (!follow.value) return
    await nextTick()
    toEnd()
  },
  { deep: true },
)

onMounted(() => {
  if (chat.value) toEnd()
  // On a phone the keyboard would cover the page before anything was read.
  if (matchMedia('(pointer: fine)').matches) input.value?.focus()
})
</script>

<template>
  <main ref="scroller" class="stage min-h-0 min-w-0 overflow-y-auto" @scroll.passive="onScroll">
    <div class="mx-auto flex min-h-full max-w-5xl flex-col px-4 pt-6 sm:px-8 sm:pt-9">
      <div v-if="problem" class="mb-8 rounded-2xl border border-destructive p-5" role="alert">
        <p class="font-semibold">No model to talk to</p>
        <p class="mt-1 break-words">{{ problem }}</p>
        <p class="mt-1 text-muted-foreground">
          In LM Studio, load a model with a context length of 32,768 and start the server, or add
          another provider.
        </p>
        <div class="mt-4 flex flex-wrap gap-2">
          <Button as="a" href="#models">Open models</Button>
          <Button variant="outline" @click="start">
            <RotateCw aria-hidden="true" /> Check again
          </Button>
        </div>
      </div>
      <h1
        v-if="!chat"
        class="mb-10 max-w-[13ch] flex-1 text-[clamp(2.5rem,1.5rem+3.2vw,5rem)] leading-[0.98] font-bold tracking-[-0.04em]"
      >
        What do you want to know?
      </h1>
      <div v-else class="flex-1 space-y-16 pb-14">
        <h1 class="sr-only">{{ chat.title }}</h1>
        <ChatTurn
          v-for="(turn, index) in chat.turns"
          :key="index"
          :turn="turn"
          :can-repeat="canAsk && !chat.closed && index === chat.turns.length - 1"
          @repeat="ask(turn.question)"
        />
      </div>
      <StarterQuestions v-if="!chat" class="mb-3" :disabled="!canAsk" @ask="ask" />
      <div class="dock">
        <Button
          v-if="chat && !follow"
          variant="outline"
          class="absolute -top-12 left-1/2 size-11 -translate-x-1/2 rounded-full bg-background"
          aria-label="Go to the end"
          @click="toEnd"
        >
          <ArrowDown aria-hidden="true" />
        </Button>
        <div v-if="chat?.closed" class="rounded-2xl bg-muted p-5" role="status">
          <p class="font-semibold">This chat can be read, not continued</p>
          <p class="mt-1 text-muted-foreground">
            The chat server has started again since and no longer remembers it.
          </p>
          <Button class="mt-3" @click="moveOn">
            {{ draft ? 'Ask this in a new chat' : 'Start a new chat' }}
          </Button>
        </div>
        <ComposerBox
          v-else
          ref="input"
          v-model="draft"
          :running="running"
          :can-ask="canAsk"
          @ask="ask(draft)"
          @stop="stop(key)"
        />
        <p
          v-if="!chat && status?.first_order && status.last_order"
          class="mt-2.5 text-sm text-muted-foreground"
        >
          Answers come from {{ status.own_data ? 'your own data' : 'the demo restaurant' }}:
          {{ orders.toLocaleString('en-US') }} orders, {{ localDate(status.first_order) }} to
          {{ localDate(status.last_order) }}.
          <a href="#data" class="text-foreground underline underline-offset-4">{{
            status.own_data ? 'See the data' : 'Use your own'
          }}</a>
        </p>
      </div>
    </div>
  </main>
</template>
