<script setup lang="ts">
import { LoaderCircle, RotateCw } from '@lucide/vue'
import { computed, nextTick, onMounted, ref, useTemplateRef, watch } from 'vue'
import ImportData from '@/components/ImportData.vue'
import { Button } from '@/components/ui/button'
import {
  error,
  loadStatus,
  localDate,
  makeNewData,
  making,
  setAutoRefresh,
  status,
} from '@/lib/data'

const LENGTHS = [
  { days: 30, label: '30 days' },
  { days: 90, label: '90 days' },
  { days: 180, label: '6 months' },
  { days: 365, label: '1 year' },
]
const days = ref(90)
const confirming = ref(false)
const number = new Intl.NumberFormat('en-US')

const changes = computed(() => {
  const count = status.value?.changes ?? 0
  if (!count) return ''
  return `, including ${number.format(count)} ${count === 1 ? 'change' : 'changes'} made in the chat or other apps`
})

function start() {
  confirming.value = false
  void makeNewData(days.value)
}

async function toggle(event: Event) {
  const box = event.target as HTMLInputElement
  await setAutoRefresh(box.checked)
  box.checked = status.value?.auto_refresh ?? false // the server's answer, also after an error
}

// The buttons are far below the message: bring it into view.
const alert = useTemplateRef('alert')
watch(error, async (message) => {
  if (!message) return
  await nextTick()
  alert.value?.scrollIntoView({ block: 'center' })
})

onMounted(loadStatus)
</script>

<template>
  <main class="flex-1 overflow-y-auto [scrollbar-gutter:stable]">
    <div class="mx-auto max-w-3xl space-y-10 px-4 py-8 sm:px-6 sm:py-12">
      <div>
        <h1 class="text-3xl font-bold tracking-tight">Data</h1>
        <p class="mt-2 max-w-prose text-muted-foreground">
          <template v-if="status?.own_data">
            This is your restaurant's own data. The chat answers from it.
          </template>
          <template v-else>
            The restaurant is made up, and so is everything it sold. The chat answers from this
            data.
          </template>
        </p>
      </div>

      <div v-if="error" ref="alert" class="rounded-md border border-destructive p-4" role="alert">
        <p class="break-words">{{ error }}</p>
        <Button v-if="!status" class="mt-3" variant="outline" size="sm" @click="loadStatus">
          <RotateCw aria-hidden="true" /> Try again
        </Button>
      </div>
      <p v-else-if="!status" class="text-muted-foreground" role="status">Loading…</p>

      <template v-if="status">
        <section>
          <h2 class="border-b-2 border-primary pb-1 text-lg font-bold text-primary">
            What is in it
          </h2>
          <p v-if="status.first_order && status.last_order" class="py-3">
            Orders from {{ localDate(status.first_order) }} to
            {{ localDate(status.last_order, true)
            }}<template v-if="status.created_at"
              >, {{ status.own_data ? 'imported' : 'made' }} on {{ localDate(status.created_at, true) }}</template
            >.
          </p>
          <p v-else class="py-3">There are no orders.</p>
          <dl class="grid gap-x-12 sm:grid-cols-2">
            <div
              v-for="table in status.tables"
              :key="table.name"
              class="flex justify-between border-b py-2"
            >
              <dt>{{ table.name }}</dt>
              <dd class="font-medium">{{ number.format(table.rows) }}</dd>
            </div>
          </dl>
          <details v-if="status.own_data" class="mt-4">
            <summary class="cursor-pointer">What the chat cannot answer from this data</summary>
            <ul class="mt-2 list-disc space-y-1 pl-5 text-muted-foreground">
              <li v-for="(text, name) in status.not_recorded" :key="name">{{ text }}</li>
            </ul>
          </details>
        </section>

        <ImportData />

        <section>
          <h2 class="border-b-2 border-primary pb-1 text-lg font-bold text-primary">
            {{ status.own_data ? 'Go back to demo data' : 'Make new demo data' }}
          </h2>
          <p v-if="making" class="flex items-center gap-2 py-4" role="status">
            <LoaderCircle class="size-4 shrink-0 animate-spin" aria-hidden="true" />
            Preparing the data. This can take a minute; the old data stays until it is ready.
          </p>
          <div v-else-if="confirming" class="mt-4 rounded-md bg-muted p-5">
            <p class="font-semibold">
              {{ status.own_data ? 'Delete the data you imported?' : 'Delete all current data?' }}
            </p>
            <p class="mt-1">
              Everything listed above is replaced{{ changes }}. This cannot be undone. Earlier
              answers in the chat may name orders that no longer exist.
            </p>
            <div class="mt-4 flex flex-wrap gap-2">
              <Button @click="start">Delete and make new data</Button>
              <Button variant="ghost" @click="confirming = false">Keep the data</Button>
            </div>
          </div>
          <template v-else>
            <fieldset class="mt-4">
              <legend>How much history?</legend>
              <div class="mt-2 flex flex-wrap gap-x-6 gap-y-2">
                <label v-for="length in LENGTHS" :key="length.days" class="flex items-center gap-2">
                  <input v-model="days" type="radio" :value="length.days" class="size-4 accent-primary" />
                  {{ length.label }}
                </label>
              </div>
            </fieldset>
            <Button class="mt-4" variant="outline" @click="confirming = true">
              Make new data…
            </Button>
          </template>
        </section>

        <section v-if="!status.own_data">
          <h2 class="border-b-2 border-primary pb-1 text-lg font-bold text-primary">
            Automatic refresh
          </h2>
          <label class="mt-4 flex items-start gap-3">
            <input
              type="checkbox"
              class="mt-1 size-4 shrink-0 accent-primary"
              :checked="status.auto_refresh"
              :disabled="status.auto_refresh_locked || making"
              @change="toggle"
            />
            <span>
              Replace the data when it is more than a day old
              <span class="block text-muted-foreground">
                Checked each time the restaurant server starts, so that “today” has sales. Turn it
                off to keep the orders you added.
              </span>
              <span v-if="status.auto_refresh_locked" class="mt-1 block">
                Turned off by the setting POS_DEMO_REFRESH=0.
              </span>
            </span>
          </label>
        </section>
      </template>
    </div>
  </main>
</template>
