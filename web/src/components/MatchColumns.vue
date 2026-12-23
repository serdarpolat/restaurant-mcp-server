<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import {
  closesSameDay,
  columnProblem,
  type Field,
  type Group,
  hintOf,
  labelOf,
  meaningOf,
  openCount,
  takesTime,
  timeProblem,
  valueLabel,
  type Words,
  wordsOf,
} from '@/lib/matching'

const props = defineProps<{
  label: string
  rowName: string // what a row of these files is
  groups: Group[]
  words: Words
  disabled: boolean
}>()
const emit = defineEmits<{
  column: [group: Group, field: string, column: string, every: string]
  time: [group: Group, field: string, column: string]
  nextDay: [group: Group, nextDay: boolean]
  word: [field: string, word: string, value: string]
}>()

const id = useId()
const number = new Intl.NumberFormat('en-US')
const open = computed(() => openCount(props.groups, props.words))

const partsOf = (group: Group) => {
  const required = group.look.fields.filter((f) => f.required)
  const optional = group.look.fields.filter((f) => !f.required)
  return { required, optional, used: optional.filter((f) => group.choice.columns[f.name]).length }
}
/** An optional part is shown when something in it was proposed or is open, and stays so. */
const unfolded = ref<Record<string, boolean>>({})
watch(
  () =>
    props.groups
      .filter((g) => partsOf(g).used || openCount([g], props.words, true))
      .map((g) => g.key)
      .join('\n'),
  (keys) => {
    for (const key of keys.split('\n')) unfolded.value[key] = true
  },
  { immediate: true },
)

/** The words of all files are asked once, below the first file that uses the column. */
function wordsBelow(group: Group, field: Field) {
  if (!field.choices || !group.choice.columns[field.name] || group.choice.every[field.name]) return []
  const first = props.groups.find(
    (g) => g.choice.columns[field.name] && !g.choice.every[field.name],
  )
  return first === group && columnProblem(group, field) === null ? wordsOf(props.groups, field.name) : []
}
const examplesOf = (group: Group, column?: string) =>
  group.look.columns.find((c) => c.name === column)?.examples.join(', ')

function choose(group: Group, field: Field, event: Event) {
  const [kind, ...rest] = (event.target as HTMLSelectElement).value.split(':')
  const value = rest.join(':')
  emit('column', group, field.name, kind === 'column' ? value : '', kind === 'every' ? value : '')
}
const chosen = ({ choice }: Group, { name }: Field) =>
  choice.every[name]
    ? `every:${choice.every[name]}`
    : choice.columns[name]
      ? `column:${choice.columns[name]}`
      : ''
</script>

<template>
  <section class="match" :aria-labelledby="id">
    <header :class="open ? 'open' : 'done'">
      <h4 :id="id" class="text-xl font-bold">{{ label }}</h4>
      <p class="font-semibold" role="status">{{ open ? `${open} left to match` : 'All matched' }}</p>
    </header>
    <div v-for="(group, g) in groups" :key="group.key" class="group">
      <p v-if="groups.length > 1" class="pt-3 font-semibold break-words">
        {{ group.names.join(', ') }}
      </p>
      <component
        :is="part.optional ? 'details' : 'div'"
        v-for="part in [
          { optional: false, fields: partsOf(group).required },
          { optional: true, fields: partsOf(group).optional },
        ]"
        :key="String(part.optional)"
        :open="part.optional ? unfolded[group.key] : undefined"
        @toggle="part.optional && (unfolded[group.key] = $event.target.open)"
      >
        <summary v-if="part.optional" class="cursor-pointer border-t py-3.5 font-semibold">
          Optional: {{ partsOf(group).used }} of {{ part.fields.length }} matched
        </summary>
        <template v-for="field in part.fields" :key="field.name">
          <div class="row">
            <label :for="`${id}-${g}-${field.name}`">
              <span class="font-semibold">{{ labelOf(field.name) }}</span>
              <span v-if="hintOf(field.name)" class="note">{{ hintOf(field.name) }}</span>
            </label>
            <select
              :id="`${id}-${g}-${field.name}`"
              :value="chosen(group, field)"
              :disabled="disabled"
              :class="{ need: columnProblem(group, field) !== null }"
              :aria-describedby="`${id}-${g}-${field.name}-note`"
              @change="choose(group, field, $event)"
            >
              <option value="">{{ field.required ? 'Choose…' : 'Do not use' }}</option>
              <option v-for="column in group.look.columns" :key="column.name" :value="`column:${column.name}`">
                {{ column.name }}
              </option>
              <optgroup v-if="field.name === 'channel'" label="Not in my file">
                <option v-for="value in field.choices" :key="value" :value="`every:${value}`">
                  Every order is {{ valueLabel(value).toLowerCase() }}
                </option>
              </optgroup>
            </select>
            <p :id="`${id}-${g}-${field.name}-note`" class="note tabular-nums">
              <span v-if="columnProblem(group, field)" class="text-foreground">
                {{ columnProblem(group, field) }}
              </span>
              <template v-else>{{ examplesOf(group, group.choice.columns[field.name]) }}</template>
            </p>
            <template v-if="takesTime(group, field.name)">
              <label :for="`${id}-${g}-${field.name}-time`" class="second">
                <span class="sr-only">{{ labelOf(field.name) }}: </span>Time
              </label>
              <select
                :id="`${id}-${g}-${field.name}-time`"
                :value="group.choice.times[field.name] ?? ''"
                :disabled="disabled"
                :class="{ need: timeProblem(group, field.name) !== null }"
                :aria-describedby="`${id}-${g}-${field.name}-time-note`"
                @change="
                  emit('time', group, field.name, ($event.target as HTMLSelectElement).value)
                "
              >
                <option value="">
                  {{ timeProblem(group, field.name) === '' ? 'Choose the time…' : 'No other column' }}
                </option>
                <option v-for="column in group.look.columns" :key="column.name" :value="column.name">
                  {{ column.name }}
                </option>
              </select>
              <p :id="`${id}-${g}-${field.name}-time-note`" class="note tabular-nums">
                <span v-if="timeProblem(group, field.name)" class="text-foreground">
                  {{ timeProblem(group, field.name) }}
                </span>
                <template v-else>{{ examplesOf(group, group.choice.times[field.name]) }}</template>
              </p>
              <label v-if="field.name === 'closed_at' && closesSameDay(group)" class="wide">
                <input
                  type="checkbox"
                  class="mt-1 size-4 shrink-0"
                  :checked="group.choice.next_day"
                  :disabled="disabled"
                  @change="emit('nextDay', group, ($event.target as HTMLInputElement).checked)"
                />
                <span>
                  Orders can close after midnight
                  <span class="note">
                    A closing time before the opening time is then on the next day. Otherwise the
                    check stops at it.
                  </span>
                </span>
              </label>
            </template>
          </div>
          <fieldset v-if="wordsBelow(group, field).length" class="words" :disabled="disabled">
            <legend class="sr-only">Words for {{ labelOf(field.name) }}</legend>
            <p class="pt-3 pb-2 font-semibold break-words" aria-hidden="true">
              What do the words in “{{ group.choice.columns[field.name] }}” mean?
            </p>
            <div v-for="word in wordsBelow(group, field)" :key="word.key" class="row">
              <label :for="`${id}-${field.name}-${word.key}`" class="break-words">{{ word.text }}</label>
              <select
                :id="`${id}-${field.name}-${word.key}`"
                :value="meaningOf(word, field.name, words) ?? 'open'"
                :class="{ need: meaningOf(word, field.name, words) === null }"
                @change="
                  emit('word', field.name, word.key, ($event.target as HTMLSelectElement).value)
                "
              >
                <option value="open" disabled>Choose…</option>
                <option v-for="value in field.choices" :key="value" :value="value">
                  {{ valueLabel(value) }}
                </option>
                <option v-if="field.name === 'payment_method'" value="">Leave empty</option>
              </select>
              <p class="note tabular-nums">{{ number.format(word.count) }} {{ word.count === 1 ? rowName : `${rowName}s` }}</p>
            </div>
          </fieldset>
        </template>
      </component>
    </div>
  </section>
</template>

<style scoped>
.group {
  padding: 0.25rem 1.25rem;
}
.group + .group {
  border-top: 1px solid var(--border);
}
.second {
  color: var(--muted-foreground);
}
@container (width >= 38rem) {
  .second {
    text-align: right;
  }
  .wide {
    grid-column: 2 / -1;
  }
}
.wide {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
}
.words {
  min-width: 0;
  margin-bottom: 0.875rem;
  padding: 0 1rem;
  border-radius: 1rem;
  background: var(--card);
}
.words .row {
  padding-block: 0.5rem;
  border-top: 1px solid var(--border);
}
.words select {
  background: var(--background);
}
</style>
