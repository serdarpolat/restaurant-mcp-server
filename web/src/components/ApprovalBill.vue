<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { type ApprovalPart, errorOf } from '@/lib/chat'

const props = defineProps<{ part: ApprovalPart }>()
// The server's question is also used in clients without buttons.
const message = computed(() => props.part.message.replace(/ \((yes \/ no|evet \/ hayır)\)$/, ''))
const sending = ref(false)
const error = ref('')
const outcome = computed(
  () =>
    ({
      waiting: '',
      approved: 'Approved by you',
      declined: 'Declined. Nothing was changed.',
      stopped: 'Stopped before you answered. Nothing was changed.',
    })[props.part.state],
)

async function answer(approve: boolean) {
  sending.value = true
  error.value = ''
  try {
    const response = await fetch(`/api/approvals/${props.part.id}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve }),
    })
    if (!response.ok) error.value = await errorOf(response)
  } catch {
    error.value = 'The chat server cannot be reached. Nothing was sent.'
  }
  // On success the buttons go away when the server confirms the answer in the stream.
  if (error.value) sending.value = false
}
</script>

<template>
  <section class="max-w-md py-2 drop-shadow-md" aria-label="Approval needed">
    <div class="bill bg-secondary px-6 pt-5 text-secondary-foreground">
      <p class="text-lg leading-snug font-medium whitespace-pre-line break-words">{{ message }}</p>
      <div v-if="part.state === 'waiting'" class="mt-5 flex flex-wrap gap-2">
        <Button class="bg-mint-ink text-mint hover:bg-mint-ink/85" :disabled="sending" @click="answer(true)">Approve</Button>
        <Button
          variant="ghost"
          class="hover:bg-mint-ink/10 hover:text-inherit"
          :disabled="sending"
          @click="answer(false)"
        >
          Decline
        </Button>
      </div>
      <p v-else class="mt-4 font-semibold" role="status">{{ outcome }}</p>
      <p v-if="error" class="mt-3 text-sm font-semibold" role="alert">{{ error }}</p>
    </div>
  </section>
</template>
