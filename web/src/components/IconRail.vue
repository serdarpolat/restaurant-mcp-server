<script setup lang="ts">
import { ChartColumn, Cpu, Database, LoaderCircle, MessagesSquare, Moon, Plus, Sun } from '@lucide/vue'
import { computed } from 'vue'
import { chats, isRunning } from '@/lib/chats'
import { problem } from '@/lib/models'
import { theme, toggleTheme } from '@/lib/theme'

defineProps<{ page: string; chatId: string | null; figures: boolean }>()
defineEmits<{ chats: []; figures: [] }>()

const answering = computed(() => chats.value.some(isRunning))
</script>

<template>
  <nav class="rail" aria-label="Main">
    <a href="#chat" class="new" :aria-current="page === 'chat' && !chatId ? 'page' : undefined">
      <span class="icon"><Plus aria-hidden="true" /></span>New chat
    </a>
    <button
      type="button"
      aria-haspopup="dialog"
      :class="page === 'chat' && chatId && 'current'"
      @click="$emit('chats')"
    >
      <span class="icon">
        <LoaderCircle v-if="answering" class="animate-spin" role="img" aria-label="Answering" />
        <MessagesSquare v-else aria-hidden="true" /> </span
      >Chats
    </button>
    <button
      v-if="figures"
      type="button"
      class="to-figures"
      aria-haspopup="dialog"
      @click="$emit('figures')"
    >
      <span class="icon"><ChartColumn aria-hidden="true" /></span>Figures
    </button>
    <a href="#data" class="mt-auto" :aria-current="page === 'data' ? 'page' : undefined">
      <span class="icon"><Database aria-hidden="true" /></span>Data
    </a>
    <a href="#models" :aria-current="page === 'models' ? 'page' : undefined">
      <span class="icon"><Cpu aria-hidden="true" /></span>
      <span v-if="problem" class="text-destructive">Not ready</span>
      <template v-else>Models</template>
    </a>
    <button
      type="button"
      :aria-label="theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'"
      @click="toggleTheme"
    >
      <span class="icon"><component :is="theme === 'dark' ? Sun : Moon" aria-hidden="true" /></span>
      {{ theme === 'dark' ? 'Light' : 'Dark' }}
    </button>
  </nav>
</template>

<style scoped>
.rail {
  flex-direction: column;
  align-items: center;
  gap: 0.875rem;
  width: 5.5rem;
  flex: none;
  padding-block: 0.875rem 1.25rem;
  overflow-y: auto;
}
.rail > * {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.25rem;
  border-radius: 1rem;
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  font-weight: 500;
}
/* The figures are on the page then. */
@media (width >= 80rem) {
  .rail > .to-figures {
    display: none;
  }
}
.icon {
  display: grid;
  place-items: center;
  width: 3.25rem;
  height: 2.75rem;
  border-radius: 1rem;
  transition: background-color 150ms;
}
.icon :deep(svg) {
  width: 1.375rem;
  height: 1.375rem;
}
.rail > :hover,
.rail > :is([aria-current], .current) {
  color: var(--foreground);
}
.rail > :hover .icon {
  background: var(--accent);
}
.rail > :is([aria-current], .current) .icon {
  background: var(--muted);
}
.rail > .new .icon,
.rail > .new:hover .icon {
  background: var(--yellow);
  color: var(--yellow-ink);
}
</style>
