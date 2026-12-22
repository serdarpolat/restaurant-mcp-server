<script setup lang="ts">
import { Check, Copy, RotateCw } from '@lucide/vue'
import { computed, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { chartsOf } from '@/lib/chart'
import { type ApprovalPart, changedData, type TextPart, type ToolPart, type Turn } from '@/lib/chat'
import { renderMarkdown } from '@/lib/markdown'
import ApprovalBill from './ApprovalBill.vue'
import DataChart from './DataChart.vue'
import ToolTrail from './ToolTrail.vue'

const props = defineProps<{ turn: Turn; canRepeat: boolean }>()
defineEmits<{ repeat: [] }>()

const thinking = computed(() => {
  const last = props.turn.parts.at(-1)
  if (!props.turn.running) return false
  if (!last) return true
  return last.kind === 'text' ? !last.open : !['running', 'waiting'].includes(last.state)
})

type Block = TextPart | ApprovalPart | { kind: 'tools'; tools: ToolPart[] }
/** Look-ups that follow each other are one block. */
const blocks = computed(() => {
  const found: Block[] = []
  for (const part of props.turn.parts) {
    const last = found.at(-1)
    if (part.kind !== 'tool') found.push(part)
    else if (last?.kind === 'tools') last.tools.push(part)
    else found.push({ kind: 'tools', tools: [part] })
  }
  return found
})

const answer = computed(() => {
  const last = props.turn.parts.at(-1)
  return last?.kind === 'text' ? last : null
})
/** A short first sentence is the headline of the report. */
const hasLead = (part: Block) => {
  if (part !== answer.value) return false
  const first = answer.value.text.trimStart().split('\n\n', 1)[0]!
  return first.length <= 180 && /^[^#|>\-*\d]|^\*\*/.test(first) && !first.includes('\n')
}

// Drawn when the answer is complete, below it: nothing the user reads moves.
const watched = props.turn.running
const charts = computed(() =>
  props.turn.running || !answer.value || props.turn.error
    ? []
    : chartsOf(props.turn.parts.filter((part) => part.kind === 'tool')),
)

// Asking again could do it a second time, so there is no button for it.
const warning = computed(() => {
  if (props.turn.running || !props.turn.error) return ''
  return {
    no: '',
    maybe: 'An action may have been carried out. Check before you ask for it again.',
    yes: 'The action above was carried out. Asking again could do it a second time.',
  }[changedData(props.turn)]
})

const copied = ref(false)
async function copy() {
  try {
    await navigator.clipboard.writeText(answer.value!.text)
    copied.value = true
    setTimeout(() => (copied.value = false), 2000)
  } catch {
    copied.value = false
  }
}
</script>

<template>
  <article>
    <h2
      class="text-3xl leading-tight font-bold tracking-[-0.03em] text-balance whitespace-pre-wrap [overflow-wrap:anywhere]"
    >
      {{ turn.question }}
    </h2>
    <div class="mt-5 space-y-5">
      <template v-for="(block, index) in blocks" :key="index">
        <!-- eslint-disable-next-line vue/no-v-html: markdown-it with HTML turned off -->
        <div
          v-if="block.kind === 'text'"
          class="answer prose prose-lg max-w-none"
          :class="hasLead(block) && 'lead'"
          v-html="renderMarkdown(block.text)"
        />
        <ToolTrail v-else-if="block.kind === 'tools'" :tools="block.tools" :running="turn.running" />
        <ApprovalBill v-else :part="block" />
      </template>
      <p v-if="thinking" class="thinking w-fit text-sm" role="status">Thinking…</p>

      <DataChart v-for="(chart, index) in charts" :key="index" :chart="chart" :draw="watched" />

      <p v-if="turn.error" class="break-words text-destructive" role="alert">{{ turn.error }}</p>
      <p v-if="warning" class="font-medium">{{ warning }}</p>
      <div v-if="!turn.running && (answer || (turn.error && !warning))" class="-ml-2 flex gap-1">
        <Button v-if="answer" variant="ghost" size="sm" class="text-muted-foreground" @click="copy">
          <component :is="copied ? Check : Copy" aria-hidden="true" />
          <span aria-live="polite">{{ copied ? 'Copied' : 'Copy answer' }}</span>
        </Button>
        <Button
          v-if="turn.error && canRepeat && !warning"
          variant="ghost"
          size="sm"
          class="text-muted-foreground"
          @click="$emit('repeat')"
        >
          <RotateCw aria-hidden="true" /> Ask again
        </Button>
      </div>
    </div>
  </article>
</template>
