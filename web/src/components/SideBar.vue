<script setup lang="ts">
import { Cpu, Database, LoaderCircle, Moon, Plus, Sun, Trash2 } from '@lucide/vue'
import { computed, nextTick, onMounted, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { byAge, type Chat, chats, isRunning, notStored, remove, removeAll } from '@/lib/chats'
import { loadStatus, status } from '@/lib/data'
import { active, problem } from '@/lib/models'
import { theme, toggleTheme } from '@/lib/theme'

const props = defineProps<{ page: string; chatId: string | null }>()
defineEmits<{ go: [] }>()

const groups = computed(() => byAge(chats.value))
const confirming = ref<string | null>(null) // a chat's id, or 'all'
const list = ref<HTMLElement>()

async function confirm(what: string | null) {
  confirming.value = what
  await nextTick()
  list.value?.querySelector<HTMLElement>('[data-confirm]')?.focus()
}

function removeChat(chat: Chat) {
  confirming.value = null
  if (props.chatId === chat.id) location.hash = '#chat'
  remove(chat.id)
}

function clear() {
  confirming.value = null
  if (props.chatId) location.hash = '#chat'
  removeAll()
}

// The model's own name: "mistralai/magistral-small" is shown without its maker.
const model = computed(() => active.value?.model.split('/').at(-1) ?? 'None chosen')
const data = computed(() =>
  status.value ? (status.value.own_data ? 'Your own' : 'Demo restaurant') : '',
)

onMounted(() => {
  if (!status.value) void loadStatus()
})
</script>

<template>
  <div class="flex h-full flex-col text-base">
    <div class="px-3 pt-4 pb-3">
      <p class="px-2 pb-4 text-2xl font-bold tracking-[-0.03em]">Restaurant</p>
      <Button as="a" href="#chat" class="w-full justify-start" @click="$emit('go')">
        <Plus aria-hidden="true" /> New chat
      </Button>
    </div>

    <nav ref="list" class="min-h-0 flex-1 overflow-y-auto px-3 pb-4" aria-label="Chats">
      <p v-if="!groups.length" class="px-2 pt-2 text-muted-foreground">
        Your chats will be listed here. They are kept in this browser only.
      </p>
      <section v-for="group in groups" :key="group.title" class="pt-3">
        <h2 class="px-2 pb-1 text-xs font-medium text-muted-foreground">{{ group.title }}</h2>
        <ul>
          <li v-for="chat in group.chats" :key="chat.id" class="group relative">
            <div v-if="confirming === chat.id" class="rounded-xl bg-accent p-2">
              <p>Delete this chat?</p>
              <div class="mt-1.5 flex gap-1">
                <Button size="sm" data-confirm @click="removeChat(chat)">Delete</Button>
                <Button size="sm" variant="ghost" @click="confirming = null">Keep</Button>
              </div>
            </div>
            <template v-else>
              <a
                :href="`#chat/${chat.id}`"
                class="flex min-h-9 items-center gap-2 rounded-xl py-1.5 pr-9 pl-2 hover:bg-accent aria-[current]:bg-accent aria-[current]:font-semibold"
                :aria-current="page === 'chat' && chatId === chat.id ? 'page' : undefined"
                :title="chat.title"
                @click="$emit('go')"
              >
                <span class="truncate">{{ chat.title }}</span>
                <LoaderCircle
                  v-if="isRunning(chat)"
                  class="ml-auto size-3.5 shrink-0 animate-spin"
                  role="img"
                  aria-label="Answering"
                />
              </a>
              <button
                type="button"
                class="absolute top-0 right-0 grid size-9 place-items-center rounded-xl text-muted-foreground opacity-0 group-hover:opacity-100 hover:text-destructive focus-visible:opacity-100 pointer-coarse:opacity-100"
                :aria-label="`Delete chat: ${chat.title}`"
                @click="confirm(chat.id)"
              >
                <Trash2 class="size-4" aria-hidden="true" />
              </button>
            </template>
          </li>
        </ul>
      </section>
      <p v-if="notStored" class="px-2 pt-3 text-destructive">
        This browser does not store the chats. They are gone when you close the page.
      </p>
      <div v-if="confirming === 'all'" class="mt-4 rounded-xl bg-accent p-2">
        <p>Delete all {{ chats.length }} chats? This cannot be undone.</p>
        <div class="mt-1.5 flex gap-1">
          <Button size="sm" data-confirm @click="clear">Delete all</Button>
          <Button size="sm" variant="ghost" @click="confirming = null">Keep</Button>
        </div>
      </div>
      <button
        v-else-if="chats.length > 1"
        type="button"
        class="mt-3 min-h-9 px-2 text-muted-foreground hover:text-foreground hover:underline"
        @click="confirm('all')"
      >
        Delete all chats
      </button>
    </nav>

    <nav class="border-t px-3 py-3" aria-label="Settings">
      <a
        v-for="item in [
          { name: 'data', label: 'Data', icon: Database, value: data, alert: false },
          { name: 'models', label: 'Model', icon: Cpu, value: model, alert: !!problem },
        ]"
        :key="item.name"
        :href="`#${item.name}`"
        class="flex min-h-10 items-center gap-2.5 rounded-xl px-2 py-1.5 hover:bg-accent aria-[current]:bg-accent"
        :aria-current="page === item.name ? 'page' : undefined"
        @click="$emit('go')"
      >
        <component :is="item.icon" class="size-4 shrink-0" aria-hidden="true" />
        <span class="font-medium">{{ item.label }}</span>
        <span
          class="ml-auto truncate"
          :class="item.alert ? 'text-destructive' : 'text-muted-foreground'"
          :title="item.value"
        >
          {{ item.alert ? 'Not ready' : item.value }}
        </span>
      </a>
      <button
        type="button"
        class="flex min-h-10 w-full items-center gap-2.5 rounded-xl px-2 py-1.5 font-medium hover:bg-accent"
        @click="toggleTheme"
      >
        <component :is="theme === 'dark' ? Sun : Moon" class="size-4 shrink-0" aria-hidden="true" />
        {{ theme === 'dark' ? 'Light theme' : 'Dark theme' }}
      </button>
    </nav>
  </div>
</template>
