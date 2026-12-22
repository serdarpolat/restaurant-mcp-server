<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { type Preset, presets, providers } from '@/lib/models'
import ProviderCard from './ProviderCard.vue'
import ProviderForm from './ProviderForm.vue'

const OTHER: Preset = { name: '', kind: 'openai', base_url: '', key: false }
const adding = ref<Preset | null>(null)
const form = ref<HTMLElement>()

async function add(preset: Preset) {
  adding.value = preset
  await nextTick()
  form.value?.querySelector<HTMLInputElement>('input[required]:placeholder-shown, input')?.focus()
}
</script>

<template>
  <main class="min-h-0 min-w-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
    <div class="mx-auto max-w-5xl px-3.5 pt-8 pb-16 sm:pt-12">
      <div class="px-1 pb-8">
        <h1 class="text-5xl font-bold tracking-[-0.04em]">Models</h1>
        <p class="mt-2 max-w-prose text-lg text-muted-foreground">
          Pick the model that answers in the chat. It must support tool calling, and local models
          need a context length of 32,768.
        </p>
      </div>

      <ProviderCard v-for="provider in providers" :key="provider.id" :provider="provider" />

      <section class="setting">
        <h2 class="text-lg font-bold">Add a provider</h2>
        <div class="flex flex-wrap gap-2">
          <Button
            v-for="preset in presets"
            :key="preset.name"
            variant="outline"
            :aria-pressed="adding?.name === preset.name"
            class="aria-pressed:border-mark aria-pressed:bg-muted"
            @click="add(preset)"
          >
            {{ preset.name }}
          </Button>
          <Button
            variant="outline"
            :aria-pressed="adding?.name === ''"
            class="aria-pressed:border-mark aria-pressed:bg-muted"
            @click="add(OTHER)"
          >
            Other
          </Button>
        </div>
        <div v-if="adding" ref="form" class="mt-4">
          <p v-if="!adding.name" class="mb-3 text-muted-foreground">
            Any server with an OpenAI-compatible API works.
          </p>
          <ProviderForm
            :key="adding.name"
            :preset="adding"
            @saved="adding = null"
            @cancel="adding = null"
          />
        </div>
      </section>
    </div>
  </main>
</template>
