<script setup lang="ts">
import { X } from '@lucide/vue'
import { computed, useId } from 'vue'
import { FILES } from '@/lib/data'
import { openSheets, type SheetKind, type Workbook } from '@/lib/matching'

const props = defineProps<{ book: Workbook; disabled: boolean }>()
const emit = defineEmits<{ sheet: [name: string, kind: SheetKind]; remove: [] }>()

const id = useId()
const number = new Intl.NumberFormat('en-US')
const open = computed(() => openSheets(props.book))
</script>

<template>
  <section class="match" :aria-labelledby="id">
    <header :class="open ? 'open' : 'done'">
      <h4 :id="id" class="min-w-0 text-xl font-bold break-words">{{ book.name }}</h4>
      <div class="flex items-center gap-2">
        <p class="font-semibold" role="status">
          {{ open ? `${open} left to choose` : 'All chosen' }}
        </p>
        <button
          type="button"
          class="grid size-8 cursor-pointer place-items-center rounded-lg hover:bg-black/15 focus-visible:outline-current"
          :aria-label="`Remove ${book.name}`"
          :disabled="disabled"
          @click="emit('remove')"
        >
          <X class="size-4" aria-hidden="true" />
        </button>
      </div>
    </header>
    <div class="px-5 py-1">
      <div v-for="(sheet, s) in book.sheets" :key="sheet.name" class="row">
        <label :for="`${id}-${s}`" class="font-semibold break-words">{{ sheet.name }}</label>
        <select
          :id="`${id}-${s}`"
          :value="sheet.kind ?? ''"
          :disabled="disabled"
          :class="{ need: sheet.kind === null }"
          @change="
            emit('sheet', sheet.name, ($event.target as HTMLSelectElement).value as SheetKind)
          "
        >
          <option value="" disabled>Choose…</option>
          <option v-for="file in FILES" :key="file.kind" :value="file.kind">{{ file.label }}</option>
          <option value="none">Do not use</option>
        </select>
        <p class="note tabular-nums">
          {{ number.format(sheet.rows) }} {{ sheet.rows === 1 ? 'row' : 'rows' }}
        </p>
      </div>
    </div>
  </section>
</template>
