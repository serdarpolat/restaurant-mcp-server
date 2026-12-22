<script setup lang="ts">
import { ChevronRight, CircleAlert, LoaderCircle } from '@lucide/vue'
import { computed } from 'vue'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import type { ToolPart } from '@/lib/chat'
import { toolDetail, toolLabel } from '@/lib/tools'
import ResultTable from './ResultTable.vue'

const props = defineProps<{ part: ToolPart }>()
// Models often send the arguments they do not use as null.
const args = computed(() =>
  Object.fromEntries(Object.entries(props.part.args).filter(([, value]) => value !== null)),
)
const running = computed(() => props.part.state === 'running')
const note = computed(
  () => ({ running: '', done: '', failed: 'did not work', stopped: 'stopped' })[props.part.state],
)
</script>

<template>
  <Collapsible v-slot="{ open }" class="text-sm">
    <CollapsibleTrigger
      class="flex max-w-full items-center gap-2 rounded py-1 text-left text-muted-foreground hover:text-foreground"
    >
      <LoaderCircle v-if="running" class="size-4 shrink-0 animate-spin" aria-hidden="true" />
      <CircleAlert
        v-else-if="part.state === 'failed'"
        class="size-4 shrink-0 text-destructive"
        aria-hidden="true"
      />
      <ChevronRight
        v-else
        class="size-4 shrink-0 transition-transform"
        :class="open && 'rotate-90'"
        aria-hidden="true"
      />
      <span class="truncate">
        <span class="font-medium">{{ toolLabel(part.name, running) }}</span>
        <span v-if="toolDetail(part.args)">: {{ toolDetail(part.args) }}</span>
        <span v-if="note" class="text-destructive"> ({{ note }})</span>
      </span>
    </CollapsibleTrigger>
    <CollapsibleContent>
      <div class="mt-1 mb-2 max-h-96 space-y-4 overflow-auto rounded-md bg-muted p-4">
        <div>
          <p class="font-semibold">{{ part.name }}</p>
          <pre class="mt-1 font-sans whitespace-pre-wrap break-words text-muted-foreground">{{
            JSON.stringify(args, null, 2)
          }}</pre>
        </div>
        <ResultTable v-if="part.result" :result="part.result" />
      </div>
    </CollapsibleContent>
  </Collapsible>
</template>
