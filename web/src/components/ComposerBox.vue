<script setup lang="ts">
import { ArrowUp, Square } from '@lucide/vue'
import { ref } from 'vue'
import { Button } from '@/components/ui/button'

defineProps<{ running: boolean; canAsk: boolean }>()
const emit = defineEmits<{ ask: []; stop: [] }>()
const draft = defineModel<string>({ required: true })
const input = ref<HTMLTextAreaElement>()
defineExpose({ focus: () => input.value?.focus() })

function onKey(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  emit('ask')
}
</script>

<template>
  <form class="composer" @submit.prevent="$emit('ask')">
    <textarea
      ref="input"
      v-model="draft"
      rows="1"
      maxlength="8000"
      aria-label="Your question"
      placeholder="Ask about the restaurant"
      class="field-sizing-content max-h-48 min-h-15 min-w-0 flex-1 resize-none bg-transparent py-4 pl-5 text-lg outline-none placeholder:text-muted-foreground"
      @keydown="onKey"
    />
    <Button v-if="running" type="button" class="m-2 size-11" aria-label="Stop" @click="$emit('stop')">
      <Square class="fill-current" aria-hidden="true" />
    </Button>
    <Button
      v-else
      type="submit"
      class="m-2 size-11"
      aria-label="Send"
      :disabled="!canAsk || !draft.trim()"
    >
      <ArrowUp class="size-5" aria-hidden="true" />
    </Button>
  </form>
</template>
