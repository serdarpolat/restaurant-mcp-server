/** Model providers and the model in use, shared by the chat and the models page. */
import { computed, ref } from 'vue'
import { errorOf } from './chat'

export type Kind = 'openai' | 'anthropic'
export type Provider = { id: string; name: string; kind: Kind; base_url: string; has_key: boolean }
export type Preset = { name: string; kind: Kind; base_url: string; key: boolean }
export type Active = { provider_id: string; model: string }
export type ModelList = { models: string[]; default: string | null; error: string | null }
/** `api_key` null keeps the saved key. */
export type ProviderInput = { name: string; kind: Kind; base_url: string; api_key: string | null }

type State = { providers: Provider[]; active: Active | null; presets: Preset[] }

const state = ref<State>({ providers: [], active: null, presets: [] })
export const providers = computed(() => state.value.providers)
export const presets = computed(() => state.value.presets)
export const active = computed(() => state.value.active)
export const activeProvider = computed(() =>
  providers.value.find((p) => p.id === active.value?.provider_id),
)
/** Why there is no model to talk to; empty while one is chosen. */
export const problem = ref('')

/** Calls the chat server. Throws an Error with a message for the user. */
async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api/${path}`, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Error('The chat server cannot be reached. Start it with: restaurant-pos-web')
  }
  if (!response.ok) throw new Error(await errorOf(response))
  return (await response.json()) as T
}

export async function refresh() {
  state.value = await call<State>('GET', 'providers')
}

export async function activate(choice: Active) {
  await call('PUT', 'active', choice)
  state.value.active = choice
  problem.value = ''
}

/** On start: the saved choice, or the first provider's best model if nothing was chosen yet. */
export async function start() {
  problem.value = ''
  try {
    await refresh()
    const first = providers.value[0]
    if (active.value) return
    if (!first) {
      problem.value = 'Add a model provider to start.'
      return
    }
    const list = await modelsOf(first.id)
    if (list.default) await activate({ provider_id: first.id, model: list.default })
    else problem.value = list.error ?? `${first.name} has no chat model.`
  } catch (error) {
    problem.value = messageOf(error)
  }
}

export const modelsOf = (id: string) => call<ModelList>('GET', `providers/${id}/models`)

export const testProvider = (data: ProviderInput, id: string | null) =>
  call<ModelList>('POST', 'providers/test', { ...data, id })

export async function saveProvider(data: ProviderInput, id: string | null): Promise<Provider> {
  const saved = id
    ? await call<Provider>('PUT', `providers/${id}`, data)
    : await call<Provider>('POST', 'providers', data)
  await refresh()
  return saved
}

export async function removeProvider(id: string) {
  await call('DELETE', `providers/${id}`)
  await refresh()
  if (!active.value) problem.value = 'Choose a model to go on.'
}

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

/** Does this address stay on the user's own computer? */
export function isLocal(url: string): boolean {
  const host = URL.canParse(url) ? new URL(url).hostname : ''
  return ['localhost', '127.0.0.1', '[::1]', 'host.docker.internal'].includes(host)
}
