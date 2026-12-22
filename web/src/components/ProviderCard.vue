<script setup lang="ts">
import { Check, RotateCw } from '@lucide/vue'
import { computed, onMounted, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { messageOf } from '@/lib/api'
import {
  activate,
  active,
  type ModelList,
  modelsOf,
  type Provider,
  removeProvider,
} from '@/lib/models'
import ProviderForm from './ProviderForm.vue'

const props = defineProps<{ provider: Provider }>()
const SHOWN = 60
const list = ref<ModelList | null>(null)
const filter = ref('')
const error = ref('')
const mode = ref<'view' | 'edit' | 'remove'>('view')

const current = computed(() =>
  active.value?.provider_id === props.provider.id ? active.value.model : null,
)
const matches = computed(() => {
  const words = filter.value.toLowerCase().split(/\s+/)
  return (list.value?.models ?? []).filter((m) => words.every((w) => m.toLowerCase().includes(w)))
})

async function load() {
  list.value = null
  try {
    list.value = await modelsOf(props.provider.id)
  } catch (problem) {
    list.value = { models: [], default: null, error: messageOf(problem) }
  }
}

async function attempt(action: () => Promise<void>) {
  error.value = ''
  try {
    await action()
  } catch (problem) {
    error.value = messageOf(problem)
  }
}

function saved() {
  mode.value = 'view'
  void load()
}

onMounted(load)
</script>

<template>
  <section class="setting" :aria-label="provider.name">
    <div class="heading">
      <h2 class="text-lg font-bold break-words">{{ provider.name }}</h2>
      <p class="mt-0.5 text-sm break-all text-muted-foreground">{{ provider.base_url }}</p>
      <div v-if="mode === 'view'" class="mt-2 -ml-3 flex">
        <Button variant="ghost" size="sm" @click="mode = 'edit'">Edit</Button>
        <Button variant="ghost" size="sm" @click="mode = 'remove'">Remove</Button>
      </div>
    </div>

    <ProviderForm
      v-if="mode === 'edit'"
      :provider="provider"
      @saved="saved"
      @cancel="mode = 'view'"
    />
    <div v-else-if="mode === 'remove'" class="rounded-2xl bg-muted p-5">
      <p>Remove {{ provider.name }}{{ provider.has_key ? ' and its saved API key' : '' }}?</p>
      <div class="mt-3 flex gap-2">
        <Button size="sm" @click="attempt(() => removeProvider(provider.id))">Remove</Button>
        <Button size="sm" variant="ghost" @click="mode = 'view'">Keep</Button>
      </div>
    </div>
    <template v-else>
      <p v-if="!list" class=" text-muted-foreground" role="status">Loading models…</p>
      <div v-else-if="list.error || !list.models.length">
        <p class="break-words">{{ list.error ?? 'This provider has no chat model.' }}</p>
        <p v-if="current" class="mt-1 text-muted-foreground">In use: {{ current }}</p>
        <Button class="mt-2" variant="outline" size="sm" @click="load">
          <RotateCw aria-hidden="true" /> Try again
        </Button>
      </div>
      <template v-else>
        <input
          v-if="list.models.length > 12"
          v-model="filter"
          type="search"
          class="mb-2 w-full rounded-xl border border-input bg-background px-3 py-2 placeholder:text-muted-foreground"
          :aria-label="`Search ${provider.name} models`"
          :placeholder="`Search ${list.models.length} models`"
        />
        <!-- The wrapper gives the grid row its height: a scrolling list alone counts as empty. -->
        <div>
          <ul class="max-h-96 divide-y overflow-y-auto rounded-2xl border">
            <li v-for="model in matches.slice(0, SHOWN)" :key="model">
              <button
                type="button"
                class="flex min-h-11 w-full items-center gap-2 px-4 py-2.5 text-left break-all -outline-offset-2 hover:bg-accent aria-pressed:bg-muted"
                :aria-pressed="model === current"
                @click="attempt(() => activate({ provider_id: provider.id, model }))"
              >
                <span class="mr-auto" :class="model === current && 'font-semibold'">{{ model }}</span>
                <span v-if="model === current" class="flex shrink-0 items-center gap-1.5 text-sm font-medium text-mark">
                  <Check class="size-4" aria-hidden="true" /> In use
                </span>
              </button>
            </li>
          </ul>
        </div>
        <p v-if="!matches.length" class="py-3 text-muted-foreground">No model matches.</p>
        <p v-else-if="matches.length > SHOWN" class="py-2 text-sm text-muted-foreground">
          First {{ SHOWN }} of {{ matches.length }}. Search to narrow it down.
        </p>
      </template>
    </template>
    <p v-if="error" class="mt-2 text-destructive" role="alert">{{ error }}</p>
  </section>
</template>
