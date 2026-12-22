<script setup lang="ts">
import { Plus } from '@lucide/vue'
import { onMounted, onUnmounted, ref } from 'vue'
import ChatView from '@/components/ChatView.vue'
import DataView from '@/components/DataView.vue'
import ModelsView from '@/components/ModelsView.vue'
import { Button } from '@/components/ui/button'
import { active, activeProvider, start } from '@/lib/models'

const chat = ref<InstanceType<typeof ChatView>>()
const page = ref('')
function readPage() {
  const name = location.hash.slice(1)
  page.value = ['models', 'data'].includes(name) ? name : 'chat'
}

readPage()
onMounted(() => {
  addEventListener('hashchange', readPage)
  void start()
})
onUnmounted(() => removeEventListener('hashchange', readPage))
</script>

<template>
  <div class="flex h-dvh flex-col">
    <header class="flex flex-wrap items-center gap-x-6 gap-y-1 border-b px-4 py-2.5 sm:px-6">
      <p class="text-lg font-bold">Restaurant</p>
      <nav class="mr-auto flex gap-4" aria-label="Pages">
        <a
          v-for="[name, label] in [
            ['chat', 'Chat'],
            ['models', 'Models'],
            ['data', 'Data'],
          ]"
          :key="name"
          :href="`#${name}`"
          class="border-b-2 border-transparent py-1 text-muted-foreground hover:text-foreground aria-[current]:border-primary aria-[current]:text-foreground"
          :aria-current="page === name ? 'page' : undefined"
        >
          {{ label }}
        </a>
      </nav>
      <a
        v-if="page === 'chat' && active"
        href="#models"
        class="order-last w-full truncate text-sm text-muted-foreground hover:text-foreground hover:underline sm:order-none sm:w-auto sm:max-w-80"
        title="Change the model"
      >
        {{ active.model }} on {{ activeProvider?.name }}
      </a>
      <Button
        v-if="page === 'chat' && chat?.started"
        variant="outline"
        size="sm"
        @click="chat?.newChat()"
      >
        <Plus aria-hidden="true" /> New chat
      </Button>
    </header>
    <!-- The chat stays alive: an answer goes on while the user is on another page. -->
    <ChatView v-show="page === 'chat'" ref="chat" />
    <ModelsView v-if="page === 'models'" />
    <DataView v-else-if="page === 'data'" />
  </div>
</template>
