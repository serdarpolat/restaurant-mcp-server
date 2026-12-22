<script setup lang="ts">
import { computed } from 'vue'
import type { Turn } from '@/lib/chat'
import { renderMarkdown } from '@/lib/markdown'
import ApprovalBill from './ApprovalBill.vue'
import ToolCall from './ToolCall.vue'

const props = defineProps<{ turn: Turn }>()
const thinking = computed(() => {
  const last = props.turn.parts.at(-1)
  if (!props.turn.running) return false
  if (!last) return true
  return last.kind === 'text' ? !last.open : !['running', 'waiting'].includes(last.state)
})
</script>

<template>
  <article class="space-y-3">
    <h2
      class="w-fit max-w-[85%] rounded-lg bg-secondary px-4 py-2 whitespace-pre-wrap break-words text-secondary-foreground"
    >
      {{ turn.question }}
    </h2>
    <template v-for="(part, index) in turn.parts" :key="index">
      <!-- eslint-disable-next-line vue/no-v-html: markdown-it with HTML turned off -->
      <div
        v-if="part.kind === 'text'"
        class="answer prose max-w-none"
        v-html="renderMarkdown(part.text)"
      />
      <ToolCall v-else-if="part.kind === 'tool'" :part="part" />
      <ApprovalBill v-else :part="part" />
    </template>
    <p v-if="thinking" class="animate-pulse text-sm text-muted-foreground" role="status">
      Thinking…
    </p>
    <p v-if="turn.error" class="text-destructive" role="alert">{{ turn.error }}</p>
  </article>
</template>
