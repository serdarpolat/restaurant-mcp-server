<script setup lang="ts">
import { ChevronRight } from '@lucide/vue'
import { computed } from 'vue'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import type { ToolPart } from '@/lib/chat'
import ToolCall from './ToolCall.vue'

const props = defineProps<{ tools: ToolPart[]; running: boolean }>()
const failed = computed(() => props.tools.filter((tool) => tool.state === 'failed').length)
</script>

<template>
  <div v-if="running || tools.length < 3" class="text-sm">
    <ToolCall v-for="tool in tools" :key="tool.id" :part="tool" />
  </div>
  <Collapsible v-else v-slot="{ open }" class="text-sm">
    <CollapsibleTrigger
      class="flex min-h-8 items-center gap-2 rounded text-left text-muted-foreground hover:text-foreground"
    >
      <ChevronRight
        class="size-4 shrink-0 transition-transform"
        :class="open && 'rotate-90'"
        aria-hidden="true"
      />
      <span class="font-medium">Worked out in {{ tools.length }} steps</span>
      <span v-if="failed">({{ failed }} did not work)</span>
    </CollapsibleTrigger>
    <CollapsibleContent class="pl-6">
      <ToolCall v-for="tool in tools" :key="tool.id" :part="tool" />
    </CollapsibleContent>
  </Collapsible>
</template>
