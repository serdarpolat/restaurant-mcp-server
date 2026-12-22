<script setup lang="ts">
import { ChartColumn, Menu, X } from '@lucide/vue'
import IconRail from '@/components/IconRail.vue'
import { computed, onMounted, onUnmounted, ref, useTemplateRef } from 'vue'
import ChatView from '@/components/ChatView.vue'
import DataView from '@/components/DataView.vue'
import ModelsView from '@/components/ModelsView.vue'
import SideBar from '@/components/SideBar.vue'
import { Button } from '@/components/ui/button'
import WeekPanel from '@/components/WeekPanel.vue'
import { chatOf, load, onStorage } from '@/lib/chats'
import { start } from '@/lib/models'
import { loadWeek, week } from '@/lib/overview'

const page = ref('')
const chatId = ref<string | null>(null)
const drawer = useTemplateRef('drawer')
const figures = useTemplateRef('figures')
const view = useTemplateRef('view')

function ask(question: string) {
  figures.value?.close()
  void view.value?.ask(question)
}
// The figures have their own column from here on (style.css: .desk).
const wide = matchMedia('(width >= 80rem)')
const closeFigures = () => figures.value?.close()

function readPage() {
  const [name = '', id = null] = location.hash.slice(1).split('/')
  page.value = ['models', 'data'].includes(name) ? name : 'chat'
  chatId.value = page.value === 'chat' && chatOf(id) ? id : null
  drawer.value?.close()
  figures.value?.close()
  // New data, or orders taken in a chat: every visit asks for the figures again.
  if (page.value === 'chat') void loadWeek()
}
const title = computed(
  () =>
    ({ models: 'Models', data: 'Data' })[page.value] ?? chatOf(chatId.value)?.title ?? 'New chat',
)

load()
readPage()
onMounted(() => {
  addEventListener('hashchange', readPage)
  addEventListener('storage', onStorage)
  wide.addEventListener('change', closeFigures)
  void start()
})
onUnmounted(() => {
  removeEventListener('hashchange', readPage)
  removeEventListener('storage', onStorage)
  wide.removeEventListener('change', closeFigures)
})
</script>

<template>
  <div class="flex h-dvh flex-col md:flex-row">
    <IconRail
      class="hidden md:flex"
      :page="page"
      :chat-id="chatId"
      :figures="page === 'chat' && week !== null"
      @chats="drawer?.showModal()"
      @figures="figures?.showModal()"
    />

    <header class="flex items-center gap-1 border-b bg-sidebar px-2 py-1.5 md:hidden">
      <Button variant="ghost" class="size-11" aria-label="Open the menu" @click="drawer?.showModal()">
        <Menu class="size-5" aria-hidden="true" />
      </Button>
      <p class="min-w-0 truncate font-semibold">{{ title }}</p>
      <Button
        v-if="page === 'chat' && week !== null"
        variant="ghost"
        class="ml-auto size-11"
        aria-label="Show last week's figures"
        @click="figures?.showModal()"
      >
        <ChartColumn class="size-5" aria-hidden="true" />
      </Button>
    </header>
    <!-- A click on the dialog itself is a click beside the menu. -->
    <dialog ref="drawer" class="drawer" aria-label="Menu" @click.self="drawer?.close()">
      <div class="relative h-full">
        <SideBar :page="page" :chat-id="chatId" @go="drawer?.close()" />
        <Button
          variant="ghost"
          class="absolute top-2 right-2 size-11"
          aria-label="Close the menu"
          @click="drawer?.close()"
        >
          <X class="size-5" aria-hidden="true" />
        </Button>
      </div>
    </dialog>

    <ModelsView v-if="page === 'models'" />
    <DataView v-else-if="page === 'data'" />
    <div v-else class="desk" :class="week === null && 'alone'">
      <ChatView :key="chatId ?? ''" ref="view" :chat-id="chatId" />
      <aside v-if="week !== null" class="figures" aria-label="Last week's figures">
        <WeekPanel :disabled="!view?.canAsk" @ask="ask" />
      </aside>
    </div>
    <dialog
      ref="figures"
      class="drawer right"
      aria-label="Last week's figures"
      @click.self="figures?.close()"
    >
      <div class="flex min-h-full flex-col p-3.5 pt-1.5">
        <Button
          variant="ghost"
          class="mb-1.5 size-11 self-end"
          aria-label="Close the figures"
          @click="figures?.close()"
        >
          <X class="size-5" aria-hidden="true" />
        </Button>
        <WeekPanel v-if="week !== null" class="flex-1" :disabled="!view?.canAsk" @ask="ask" />
      </div>
    </dialog>
  </div>
</template>
