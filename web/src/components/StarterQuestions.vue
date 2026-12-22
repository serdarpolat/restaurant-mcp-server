<script setup lang="ts">
import { computed } from 'vue'
import { status } from '@/lib/data'

defineProps<{ disabled: boolean }>()
defineEmits<{ ask: [question: string] }>()

// Questions the demo data can answer (docs/QUESTIONS.md).
const demo = [
  'How does this month compare with last month?',
  'Which items have the worst margin?',
  'Which regulars stopped coming?',
  'What do people order with Lahmacun?',
  'Do late deliveries get worse ratings?',
  'What was our labor cost last month?',
  'Which ingredients are running low?',
  'How long do dishes take at peak hours?',
]
// Imported data: no names of the demo restaurant, nothing the files did not hold.
const own = [
  { question: 'What was our total revenue by month?' },
  { question: 'Which weekday brings in the most revenue?' },
  { question: 'At what hour do we get the most orders?' },
  { question: 'Which items sold the least?' },
  { question: 'Which items are often ordered together?' },
  { question: 'Who took the most orders?', needs: 'staff' },
  { question: 'Who are our best customers?', needs: 'customers' },
  { question: 'Which regulars stopped coming?', needs: 'customers' },
]
const questions = computed(() => {
  if (!status.value?.own_data) return demo
  const missing = status.value.not_recorded
  return own.filter(({ needs }) => !needs || !(needs in missing)).map(({ question }) => question)
})
</script>

<template>
  <ul class="flex flex-wrap justify-center gap-1.5" aria-label="Questions to start with">
    <li v-for="question in questions" :key="question">
      <button
        type="button"
        class="min-h-8 rounded-lg border border-input px-2.5 py-1 text-left text-sm transition-colors enabled:hover:border-foreground enabled:hover:bg-foreground enabled:hover:text-background disabled:opacity-60 pointer-coarse:min-h-10"
        :disabled="disabled"
        @click="$emit('ask', question)"
      >
        {{ question }}
      </button>
    </li>
  </ul>
</template>
