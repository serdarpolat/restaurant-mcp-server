import { errorOf } from './chat'

/** Calls the chat server. Throws an Error with a message for the user. */
export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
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

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))
