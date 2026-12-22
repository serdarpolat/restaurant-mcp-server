<script setup lang="ts">
import { computed } from 'vue'
import { humanize, parseResult, show, toNumber } from '@/lib/results'

const props = defineProps<{ result: string }>()
const MAX_ROWS = 50
const sections = computed(() => parseResult(props.result))
const isFigure = (rows: Record<string, unknown>[], column: string) =>
  rows.every((row) => row[column] == null || toNumber(row[column]) !== null)
</script>

<template>
  <p v-if="!sections" class="whitespace-pre-wrap break-words">{{ result }}</p>
  <div v-else class="space-y-4">
    <section v-for="(section, index) in sections" :key="index">
      <h3 v-if="section.title" class="mb-1 font-semibold">{{ section.title }}</h3>
      <dl v-if="section.facts.length" class="grid grid-cols-[auto_1fr] gap-x-6 gap-y-0.5">
        <template v-for="[key, value] in section.facts" :key="key">
          <dt class="text-muted-foreground">{{ key }}</dt>
          <dd class="break-words">{{ show(value) }}</dd>
        </template>
      </dl>
      <div v-else class="overflow-x-auto" tabindex="0">
        <table class="tabular-nums">
          <thead>
            <tr class="border-b border-input">
              <th
                v-for="column in section.columns"
                :key="column"
                class="py-1.5 pr-6 align-bottom font-medium text-muted-foreground"
                :class="isFigure(section.rows, column) ? 'text-right' : 'text-left'"
              >
                {{ humanize(column) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, n) in section.rows.slice(0, MAX_ROWS)" :key="n" class="border-b">
              <td
                v-for="column in section.columns"
                :key="column"
                class="max-w-80 py-1.5 pr-6 align-top"
                :class="isFigure(section.rows, column) && 'text-right whitespace-nowrap'"
              >
                {{ show(row[column]) }}
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="section.rows.length > MAX_ROWS" class="mt-1 text-muted-foreground">
          First {{ MAX_ROWS }} of {{ section.rows.length }} rows.
        </p>
      </div>
    </section>
  </div>
</template>
