<script setup lang="ts">
import { FileCheck, LoaderCircle, Upload } from '@lucide/vue'
import { computed, reactive, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { messageOf } from '@/lib/api'
import {
  checkFiles,
  FILES,
  type FileKind,
  type ImportReport,
  importFiles,
  localDate,
  making,
  status,
} from '@/lib/data'

const chosen = reactive<Partial<Record<FileKind, File>>>({})
const report = ref<ImportReport | null>(null)
const busy = ref<'' | 'check' | 'import'>('')
const error = ref('')
const done = ref(false)
const over = ref<FileKind | null>(null) // a file is dragged above this row

const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })
const ready = computed(() => FILES.every((file) => chosen[file.kind]))
const labelOf = (kind: string) => FILES.find((file) => file.kind === kind)?.label ?? kind
const ignored = computed(() =>
  Object.entries(report.value?.ignored_columns ?? {}).map(
    ([kind, columns]) => `${labelOf(kind)}: ${columns.join(', ')}`,
  ),
)

function choose(kind: FileKind, event: Event) {
  chosen[kind] = (event.target as HTMLInputElement).files?.[0]
  report.value = null
  error.value = ''
  done.value = false
}

async function run(what: 'check' | 'import') {
  busy.value = what
  error.value = ''
  try {
    const files = chosen as Record<FileKind, File>
    report.value = await (what === 'check' ? checkFiles(files) : importFiles(files))
    done.value = what === 'import' && report.value.ok
  } catch (problem) {
    error.value = messageOf(problem)
  }
  busy.value = ''
}
</script>

<template>
  <section class="setting">
    <h2 class="text-lg font-bold">Use your own data</h2>
    <p class="max-w-prose">
      Export your menu and orders from your POS as three CSV files. Your own files need the column
      names of the examples.
    </p>
    <p class="mt-2 max-w-prose text-muted-foreground">
      The files stay on this computer. When you ask a question, the figures in the answer go to the
      model you chose, so write a customer number instead of a name if you use a cloud provider.
    </p>

    <!-- Side by side when there is room: three places to fill, in the order of the files. -->
    <div class="files-box mt-6">
      <div class="files">
        <div
          v-for="file in FILES"
          :key="file.kind"
          class="drop"
          :class="{
            over: over === file.kind,
            filled: chosen[file.kind],
            idle: busy || making,
          }"
          @dragenter="over = file.kind"
          @dragleave="over = null"
          @drop="over = null"
        >
          <component
            :is="chosen[file.kind] ? FileCheck : Upload"
            class="size-8 shrink-0"
            aria-hidden="true"
          />
          <div class="min-w-0">
            <label :for="`file-${file.kind}`" class="text-xl font-bold">{{ file.label }}</label>
            <p class="hint mt-1 text-sm">{{ file.hint }}</p>
          </div>
          <div class="action min-w-0">
            <p v-if="chosen[file.kind]" class="font-semibold break-words">
              {{ chosen[file.kind]!.name }}
            </p>
            <p class="flex flex-wrap items-center gap-x-3 gap-y-2">
              <span class="choose">{{ chosen[file.kind] ? 'Replace' : 'Choose file' }}</span>
              <span v-if="!chosen[file.kind]" class="font-medium">or drop it here</span>
            </p>
          </div>
          <a
            :href="`/examples/${file.kind}.csv`"
            :download="`${file.kind}.csv`"
            class="relative z-10 w-fit text-sm underline underline-offset-4"
            >Download an example</a
          >
          <input
            :id="`file-${file.kind}`"
            type="file"
            accept=".csv,.txt,text/csv"
            :disabled="!!busy || making"
            class="absolute inset-0 cursor-pointer opacity-0 disabled:cursor-default"
            @change="choose(file.kind, $event)"
          />
        </div>
      </div>
    </div>

    <Button
      v-if="!report?.ok"
      class="mt-4"
      variant="outline"
      :disabled="!ready || !!busy || making"
      @click="run('check')"
    >
      <LoaderCircle v-if="busy" class="animate-spin" aria-hidden="true" /> Check the files
    </Button>

    <div aria-live="polite">
      <p v-if="error" class="mt-4 rounded-2xl border border-destructive p-4 break-words">
        {{ error }}
      </p>
      <p v-if="done" class="mt-4 rounded-2xl bg-muted p-5 font-semibold">
        Your data is in use. The chat answers from it now.
      </p>

      <div v-else-if="report && !report.ok" class="mt-4 rounded-2xl border border-destructive p-5">
        <p class="font-semibold">
          {{ number.format(report.problem_count) }}
          {{ report.problem_count === 1 ? 'problem' : 'problems' }} to fix. Nothing was changed.
        </p>
        <ul class="mt-3 space-y-2">
          <li v-for="(problem, index) in report.problems" :key="index" class="break-words">
            <span class="text-muted-foreground">
              {{ labelOf(problem.file)
              }}<template v-if="problem.row">, row {{ problem.row }}</template
              ><template v-if="problem.column">, {{ problem.column }}</template
              >:
            </span>
            {{ problem.message }}
          </li>
        </ul>
        <p v-if="report.problem_count > report.problems.length" class="mt-3 text-muted-foreground">
          The first {{ report.problems.length }} are shown.
        </p>
      </div>

      <div v-else-if="report" class="mt-4 rounded-2xl bg-muted p-5">
        <p class="font-semibold">Compare this with your POS</p>
        <p class="mt-1">
          {{ number.format(report.orders) }} orders with
          {{ number.format(report.order_lines) }} lines and
          {{ number.format(report.menu_items) }} menu items, from
          {{ localDate(report.first_order!) }} to {{ localDate(report.last_order!) }}. Paid sales:
          <strong>{{ number.format(report.revenue!) }}</strong>.
        </p>
        <ul v-if="report.warnings.length || ignored.length" class="mt-3 list-disc space-y-1 pl-5">
          <li v-for="warning in report.warnings" :key="warning">
            {{ warning }}
          </li>
          <li v-for="columns in ignored" :key="columns">Columns not used. {{ columns }}</li>
        </ul>
        <details class="mt-3">
          <summary class="cursor-pointer">What the chat will not be able to answer</summary>
          <ul class="mt-2 list-disc space-y-1 pl-5 text-muted-foreground">
            <li v-for="gap in report.not_recorded" :key="gap">{{ gap }}</li>
          </ul>
        </details>
        <p class="mt-4">
          {{ status?.own_data ? 'The data you imported before' : 'The demo data' }}
          is deleted, including orders made in the chat. This cannot be undone.
        </p>
        <div class="mt-4 flex flex-wrap gap-2">
          <Button :disabled="!!busy || making" @click="run('import')">
            <LoaderCircle v-if="busy" class="animate-spin" aria-hidden="true" />
            Delete and use my data
          </Button>
          <Button variant="ghost" :disabled="!!busy" @click="report = null">Cancel</Button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.files-box {
  container-type: inline-size;
}
.files {
  display: grid;
  gap: 0.75rem;
}
/* Three or one: two and one would leave a hole. */
@container (width >= 38rem) {
  .files {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
.drop {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
  padding: 1.25rem;
  border: 2px dashed var(--mark);
  border-radius: 1.25rem;
  background: var(--background);
  transition: background-color 150ms;
}
.hint {
  color: var(--muted-foreground);
}
/* The buttons of the three boxes stand on one line, however long the hints are. */
.action {
  display: grid;
  gap: 0.75rem;
  margin-top: auto;
}
.choose {
  padding: 0.5rem 1rem;
  border-radius: 0.75rem;
  background: var(--primary);
  color: var(--primary-foreground);
  font-weight: 600;
}
.drop:not(.idle):hover .choose {
  background: var(--primary-hover);
}
.drop.over {
  border-style: solid;
  background: color-mix(in srgb, var(--yellow) 22%, var(--background));
}
/* A file dropped on the link would open in the browser. */
.drop.over a {
  pointer-events: none;
}
.drop.filled {
  border: 2px solid var(--mint);
  background: var(--mint);
  color: var(--mint-ink);
}
.filled .hint {
  color: inherit;
}
.filled .choose,
.drop.filled:not(.idle):hover .choose {
  background: var(--mint-ink);
  color: var(--mint);
}
.drop:has(input:focus-visible) {
  outline: 3px solid var(--ring);
  outline-offset: 3px;
}
.idle {
  opacity: 0.6;
}
</style>
