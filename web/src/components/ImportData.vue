<script setup lang="ts">
import { FileCheck, LoaderCircle, TriangleAlert, Upload, X } from '@lucide/vue'
import { computed, nextTick, reactive, ref, useTemplateRef } from 'vue'
import MatchColumns from '@/components/MatchColumns.vue'
import MatchSheets from '@/components/MatchSheets.vue'
import { Button } from '@/components/ui/button'
import { messageOf } from '@/lib/api'
import {
  checkFiles,
  FILES,
  type FileKind,
  type ImportReport,
  importFiles,
  localDate,
  lookAt,
  making,
  status,
} from '@/lib/data'
import {
  type Choice,
  type Entry,
  firstChoice,
  type Group,
  groupKey,
  groupsOf,
  howToRead,
  labelOf,
  needsMatching,
  openCount,
  openSheets,
  sameFile,
  type SheetKind,
  sheetName,
  uniqueName,
  type Words,
  type Workbook,
} from '@/lib/matching'

const ICONS: Record<string, typeof Upload> = {
  empty: Upload,
  reading: LoaderCircle,
  open: TriangleAlert,
  ready: FileCheck,
}
const ROW_NAMES: Record<FileKind, string> = {
  menu: 'item',
  orders: 'order',
  order_lines: 'line',
}
const each = <T,>(make: (kind: FileKind) => T) =>
  Object.fromEntries(FILES.map(({ kind }) => [kind, make(kind)])) as Record<FileKind, T>

const boxes = reactive(each<Entry[]>(() => []))
const books = reactive<Workbook[]>([])
const choices = reactive(each<Record<string, Choice>>(() => ({}))) // by the columns of the file
const words = reactive<Words>({})
const wanted = reactive(each(() => false)) // the owner asked to match more columns
const report = ref<ImportReport | null>(null)
const busy = ref<'' | 'check' | 'import'>('')
const error = ref('')
const done = ref(false)
const over = ref<FileKind | null>(null) // a file is dragged above this box
const matching = useTemplateRef('matching')
let lastId = 0

const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })
const kindLabel = (kind: string) => FILES.find((file) => file.kind === kind)?.label ?? kind

const groups = computed(() => each((kind) => groupsOf(boxes[kind], choices[kind])))
const toMatch = computed(() =>
  FILES.filter(({ kind }) => wanted[kind] || needsMatching(groups.value[kind])),
)
const states = computed(() =>
  each((kind) => {
    const entries = boxes[kind]
    if (!entries.length) return { name: 'empty', text: '' }
    if (entries.some((e) => e.error)) return { name: 'open', text: 'A file cannot be used.' }
    if (entries.some((e) => !e.look)) return { name: 'reading', text: 'Reading…' }
    const open = openCount(groups.value[kind], words)
    if (open) return { name: 'open', text: `${open} left to match below.` }
    const matched = toMatch.value.some((file) => file.kind === kind)
    return { name: 'ready', text: matched ? 'All matched.' : 'All needed columns found.' }
  }),
)
const ready = computed(
  () => !books.some(openSheets) && FILES.every(({ kind }) => states.value[kind].name === 'ready'),
)
const unfinished = computed(
  () => books.some(openSheets) || FILES.some(({ kind }) => states.value[kind].name === 'open'),
)
const ignored = computed(() =>
  Object.entries(report.value?.ignored_columns ?? {}).map(
    ([kind, columns]) => `${kindLabel(kind)}: ${columns.join(', ')}`,
  ),
)
const canMatchMore = computed(() =>
  Object.keys(report.value?.ignored_columns ?? {}).some(
    (kind) => !toMatch.value.some((file) => file.kind === kind),
  ),
)

/** The last check says nothing about the files as they are now. */
function changed() {
  report.value = null
  error.value = ''
  done.value = false
}

function add(kind: FileKind, event: Event) {
  const input = event.target as HTMLInputElement
  for (const file of input.files ?? [])
    if (!books.some((book) => sameFile(book.file, file))) addEntry(kind, file, file.name, null)
  input.value = '' // the same file can be chosen again after it was removed
  changed()
}

function addEntry(kind: FileKind, file: File, name: string, sheet: string | null) {
  const taken = boxes[kind].map((entry) => entry.name)
  const id = ++lastId
  boxes[kind].push({ id, file, name: uniqueName(name, taken), sheet, look: null, error: '' })
  void read(kind, boxes[kind].at(-1)!)
}

async function read(kind: FileKind, entry: Entry) {
  try {
    const look = await lookAt(kind, entry.file, entry.sheet)
    if (!boxes[kind].includes(entry)) return // removed while it was read
    if (look.sheets.length) return addBook(kind, entry, look.sheets)
    if (look.error) entry.error = look.error
    else choices[kind][groupKey(look)] ??= firstChoice(look)
    entry.look = look
  } catch (problem) {
    entry.error = messageOf(problem)
  }
}

/** The file was dropped on one box, but its sheets go where they belong. */
function addBook(kind: FileKind, entry: Entry, sheets: Workbook['sheets']) {
  boxes[kind].splice(boxes[kind].indexOf(entry), 1)
  const { file } = entry
  if (books.some((book) => sameFile(book.file, file))) return
  const name = uniqueName(file.name, books.map((book) => book.name))
  books.push({ file, name, sheets })
  const book = books.at(-1)!
  for (const sheet of sheets)
    if (sheet.kind && sheet.kind !== 'none')
      addEntry(sheet.kind, file, sheetName(book, sheet.name), sheet.name)
}

function takeSheet(book: Workbook, sheet: string) {
  for (const { kind } of FILES)
    boxes[kind] = boxes[kind].filter((e) => e.file !== book.file || e.sheet !== sheet)
}

function setSheet(book: Workbook, sheet: string, kind: SheetKind) {
  takeSheet(book, sheet)
  book.sheets.find((s) => s.name === sheet)!.kind = kind
  if (kind !== 'none') addEntry(kind, book.file, sheetName(book, sheet), sheet)
  changed()
}

function removeBook(book: Workbook) {
  for (const sheet of book.sheets) takeSheet(book, sheet.name)
  books.splice(books.indexOf(book), 1)
  changed()
  document.getElementById('file-menu')?.focus()
}

function remove(kind: FileKind, entry: Entry) {
  const book = books.find((b) => b.file === entry.file)
  if (book && entry.sheet !== null) setSheet(book, entry.sheet, 'none')
  else boxes[kind].splice(boxes[kind].indexOf(entry), 1)
  changed()
  document.getElementById(`file-${kind}`)?.focus()
}

function setColumn(kind: FileKind, group: Group, field: string, column: string, every: string) {
  const choice = choices[kind][group.key]!
  choice.columns[field] = column
  choice.every[field] = every
  changed()
}

function setTime(kind: FileKind, group: Group, field: string, column: string) {
  choices[kind][group.key]!.times[field] = column
  changed()
}

function setNextDay(kind: FileKind, group: Group, nextDay: boolean) {
  choices[kind][group.key]!.next_day = nextDay
  changed()
}

function setWord(field: string, word: string, value: string) {
  words[field] = { ...words[field], [word]: value }
  changed()
}

async function matchMore() {
  for (const kind of Object.keys(report.value?.ignored_columns ?? {})) wanted[kind as FileKind] = true
  changed()
  await nextTick()
  matching.value?.scrollIntoView({ block: 'start' })
  matching.value?.focus({ preventScroll: true })
}

async function run(what: 'check' | 'import') {
  busy.value = what
  error.value = ''
  try {
    const { files, how } = howToRead(boxes, groups.value, words)
    report.value = await (what === 'check' ? checkFiles(files, how) : importFiles(files, how))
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
      Export your menu and orders from your POS as Excel (.xlsx, .xls), CSV or JSON files. A box
      takes several files, for example one per month, and one workbook can hold all three. If your
      POS uses other column names than the examples, you match them here.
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
            filled: boxes[file.kind].length,
            open: states[file.kind].name === 'open',
            idle: busy || making,
          }"
          @dragenter="over = file.kind"
          @dragleave="over = null"
          @drop="over = null"
        >
          <component
            :is="ICONS[states[file.kind].name]"
            class="size-8 shrink-0"
            :class="states[file.kind].name === 'reading' && 'animate-spin'"
            aria-hidden="true"
          />
          <div class="min-w-0">
            <label :for="`file-${file.kind}`" class="text-xl font-bold">{{ file.label }}</label>
            <p class="hint mt-1 text-sm">{{ states[file.kind].text || file.hint }}</p>
          </div>
          <ul v-if="boxes[file.kind].length" class="entries">
            <li v-for="entry in boxes[file.kind]" :key="entry.id">
              <span class="min-w-0">
                <span class="font-semibold break-words">{{ entry.name }}</span>
                <span v-if="entry.error" class="block text-sm">{{ entry.error }}</span>
              </span>
              <button
                type="button"
                :aria-label="`Remove ${entry.name}`"
                :disabled="!!busy || making"
                @click="remove(file.kind, entry)"
              >
                <X class="size-4" aria-hidden="true" />
              </button>
            </li>
          </ul>
          <div class="action min-w-0">
            <p class="flex flex-wrap items-center gap-x-3 gap-y-2">
              <span class="choose">{{ boxes[file.kind].length ? 'Add files' : 'Choose files' }}</span>
              <span v-if="!boxes[file.kind].length" class="font-medium">or drop them here</span>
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
            multiple
            accept=".csv,.txt,.xlsx,.xls,.json,text/csv,application/json"
            :disabled="!!busy || making"
            class="absolute inset-0 cursor-pointer opacity-0 disabled:cursor-default"
            @change="add(file.kind, $event)"
          />
        </div>
      </div>
    </div>

    <div v-if="books.length" class="mt-8">
      <h3 class="text-2xl font-bold tracking-tight">What is on each sheet?</h3>
      <MatchSheets
        v-for="book in books"
        :key="book.name"
        :book="book"
        :disabled="!!busy || making"
        @sheet="(sheet, kind) => setSheet(book, sheet, kind)"
        @remove="removeBook(book)"
      />
    </div>

    <div v-if="toMatch.length" ref="matching" class="mt-8" tabindex="-1">
      <h3 class="text-2xl font-bold tracking-tight">Match your columns</h3>
      <p class="mt-1 max-w-prose text-muted-foreground">
        We filled in what looks right. Compare each line with the examples from your file.
      </p>
      <MatchColumns
        v-for="file in toMatch"
        :key="file.kind"
        :label="file.label"
        :row-name="ROW_NAMES[file.kind]"
        :groups="groups[file.kind]"
        :words="words"
        :disabled="!!busy || making"
        @column="(...change) => setColumn(file.kind, ...change)"
        @time="(...change) => setTime(file.kind, ...change)"
        @next-day="(...change) => setNextDay(file.kind, ...change)"
        @word="setWord"
      />
    </div>

    <div v-if="!report?.ok" class="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2">
      <Button
        :variant="ready ? 'default' : 'outline'"
        :disabled="!ready || !!busy || making"
        @click="run('check')"
      >
        <LoaderCircle v-if="busy" class="animate-spin" aria-hidden="true" /> Check the files
      </Button>
      <p v-if="unfinished" class="text-muted-foreground">Finish the yellow parts first.</p>
      <p v-else-if="ready" class="text-muted-foreground">Nothing is saved by the check.</p>
    </div>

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
              {{ kindLabel(problem.kind)
              }}<template v-if="problem.file">, {{ problem.file }}</template
              ><template v-if="problem.row">, row {{ problem.row }}</template
              ><template v-if="problem.column"
                >, {{ labelOf(problem.column)
                }}<template v-if="problem.their_column"> ({{ problem.their_column }})</template></template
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
        <Button v-if="canMatchMore" class="mt-3" variant="outline" size="sm" @click="matchMore">
          Match more columns
        </Button>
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
.drop.over :is(a, button) {
  pointer-events: none;
}
.drop.filled {
  border: 2px solid var(--mint);
  background: var(--mint);
  color: var(--mint-ink);
}
.drop.filled.open {
  border-color: var(--yellow);
  background: var(--yellow);
  color: var(--yellow-ink);
}
.filled .hint {
  color: inherit;
}
.entries li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding-block: 0.25rem;
  border-top: 1px solid color-mix(in srgb, currentColor 30%, transparent);
  overflow-wrap: anywhere;
}
/* Above the file input, which covers the box. */
.entries button {
  position: relative;
  z-index: 10;
  display: grid;
  place-items: center;
  flex: none;
  width: 2rem;
  height: 2rem;
  border-radius: 0.5rem;
  cursor: pointer;
}
.entries button:hover {
  background: color-mix(in srgb, currentColor 15%, transparent);
}
.entries button:focus-visible {
  outline-color: currentColor;
}
.filled .choose,
.drop.filled:not(.idle):hover .choose {
  background: var(--mint-ink);
  color: var(--mint);
}
.filled.open .choose,
.drop.filled.open:not(.idle):hover .choose {
  background: var(--yellow-ink);
  color: var(--yellow);
}
.drop:has(input:focus-visible) {
  outline: 3px solid var(--ring);
  outline-offset: 3px;
}
.idle {
  opacity: 0.6;
}
</style>
