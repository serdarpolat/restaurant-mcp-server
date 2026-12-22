<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { loadStatus, status } from '@/lib/data'

defineProps<{ disabled: boolean }>()
defineEmits<{ ask: [question: string] }>()

// Questions the demo data can answer (docs/QUESTIONS.md).
const demo = [
  {
    title: 'Sales',
    questions: [
      'What was our total revenue last week?',
      'How does this month compare with last month?',
      'How much revenue came from delivery last week?',
    ],
  },
  {
    title: 'Menu',
    questions: [
      'What were the top 5 items last week?',
      'Which items have the worst margin?',
      'What do people order with Lahmacun?',
    ],
  },
  {
    title: 'Guests',
    questions: [
      'What does Lisa Thomas usually order?',
      'Which regulars stopped coming?',
      'Do late deliveries get worse ratings?',
    ],
  },
  {
    title: 'Kitchen and stock',
    questions: [
      'Which ingredients are running low?',
      'How long do dishes take at peak hours?',
      'What was our labor cost last month?',
    ],
  },
]

// Imported data: no names of the demo restaurant, nothing the files did not hold.
const own = [
  {
    title: 'Sales',
    questions: [
      'What was our total revenue by month?',
      'Which weekday brings in the most revenue?',
      'At what hour do we get the most orders?',
    ],
  },
  {
    title: 'Menu',
    questions: [
      'What are our top 5 items of all time?',
      'Which items sold the least?',
      'Which items are often ordered together?',
    ],
  },
  {
    title: 'Staff',
    needs: 'staff',
    questions: ['Who took the most orders?', 'Who has the highest average ticket?'],
  },
  {
    title: 'Guests',
    needs: 'customers',
    questions: ['Who are our best customers?', 'Which regulars stopped coming?'],
  },
]

const board = computed(() => {
  if (!status.value?.own_data) return demo
  const missing = status.value.not_recorded
  return own.filter((group) => !group.needs || !(group.needs in missing))
})

onMounted(() => {
  if (!status.value) void loadStatus()
})
</script>

<template>
  <div>
    <h1 class="text-3xl font-bold tracking-tight text-balance sm:text-4xl">
      What do you want to know about the restaurant?
    </h1>
    <div class="mt-10 grid gap-x-12 gap-y-9 sm:grid-cols-2">
      <section v-for="group in board" :key="group.title">
        <h2 class="border-b-2 border-primary pb-1 text-lg font-bold text-primary">
          {{ group.title }}
        </h2>
        <ul>
          <li v-for="question in group.questions" :key="question" class="border-b">
            <button
              type="button"
              class="w-full py-2.5 text-left hover:text-primary disabled:opacity-60 disabled:hover:text-inherit"
              :disabled="disabled"
              @click="$emit('ask', question)"
            >
              {{ question }}
            </button>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>
