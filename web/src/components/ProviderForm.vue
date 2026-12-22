<script setup lang="ts">
import { LoaderCircle } from '@lucide/vue'
import { computed, ref, useId } from 'vue'
import { Button } from '@/components/ui/button'
import { messageOf } from '@/lib/api'
import {
  isLocal,
  type Preset,
  type Provider,
  type ProviderInput,
  saveProvider,
  testProvider,
} from '@/lib/models'

const props = defineProps<{ provider?: Provider; preset?: Preset }>()
const emit = defineEmits<{ saved: [provider: Provider]; cancel: [] }>()

const from = props.provider ?? props.preset
const name = ref(from?.name ?? '')
const address = ref(from?.base_url ?? '')
const key = ref('')
const busy = ref<'test' | 'save' | ''>('')
const error = ref('')
const result = ref('')
const uid = useId()

const kind = from?.kind ?? 'openai'
const hasSavedKey = computed(
  () => !!props.provider?.has_key && address.value.trim().replace(/\/+$/, '') === props.provider.base_url,
)
const needsKey = computed(() => (props.preset?.key || kind === 'anthropic') && !hasSavedKey.value)

const data = (): ProviderInput => ({
  name: name.value,
  kind,
  base_url: address.value,
  api_key: key.value.trim() || null,
})

async function run(what: 'test' | 'save') {
  busy.value = what
  error.value = result.value = ''
  const id = props.provider?.id ?? null
  try {
    if (what === 'save') emit('saved', await saveProvider(data(), id))
    else {
      const list = await testProvider(data(), id)
      if (list.error) error.value = list.error
      else result.value = `It works: ${list.models.length} models found.`
    }
  } catch (problem) {
    error.value = messageOf(problem)
  } finally {
    busy.value = ''
  }
}

const field =
  'mt-1 w-full rounded-xl border border-input bg-background px-3 py-2 placeholder:text-muted-foreground'
</script>

<template>
  <form class="space-y-4 rounded-2xl bg-muted p-5" @submit.prevent="run('save')">
    <div>
      <label :for="`${uid}-name`" class="font-medium">Name</label>
      <input :id="`${uid}-name`" v-model="name" :class="field" required maxlength="60" />
    </div>
    <div>
      <label :for="`${uid}-address`" class="font-medium">Address</label>
      <input
        :id="`${uid}-address`"
        v-model="address"
        :class="field"
        type="url"
        required
        placeholder="https://example.com/v1"
        spellcheck="false"
      />
      <p v-if="!isLocal(address) && address" class="mt-1 text-sm text-muted-foreground">
        Your questions, and the restaurant data needed to answer them, are sent to this address.
      </p>
    </div>
    <div>
      <label :for="`${uid}-key`" class="font-medium">API key</label>
      <input
        :id="`${uid}-key`"
        v-model="key"
        :class="field"
        type="password"
        autocomplete="off"
        spellcheck="false"
        :required="needsKey"
        :placeholder="hasSavedKey ? 'Saved. Leave empty to keep it.' : needsKey ? '' : 'Not needed'"
      />
      <p class="mt-1 text-sm text-muted-foreground">
        Stored in a file on this computer and never shown again.
      </p>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <Button type="submit" :disabled="!!busy">Save</Button>
      <Button
        type="button"
        variant="outline"
        :disabled="!!busy || !address || (needsKey && !key)"
        @click="run('test')"
      >
        <LoaderCircle v-if="busy === 'test'" class="animate-spin" aria-hidden="true" />
        Test connection
      </Button>
      <Button type="button" variant="ghost" :disabled="!!busy" @click="$emit('cancel')">
        Cancel
      </Button>
    </div>
    <p v-if="error" class="break-words text-destructive" role="alert">{{ error }}</p>
    <p v-if="result" role="status">{{ result }}</p>
  </form>
</template>
