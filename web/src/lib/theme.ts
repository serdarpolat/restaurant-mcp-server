/** Dark unless the user chose light. index.html applies the stored choice before the page
 * is drawn, so that it does not flash. */
import { ref } from 'vue'

const KEY = 'restaurant-theme'
export type Theme = 'dark' | 'light'
export const theme = ref<Theme>(
  document.documentElement.dataset.theme === 'light' ? 'light' : 'dark',
)

export function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  document.documentElement.dataset.theme = theme.value
  try {
    localStorage.setItem(KEY, theme.value)
  } catch {
    // Not stored: the choice holds until the page is closed.
  }
}
