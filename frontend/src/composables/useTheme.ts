import { ref, computed } from 'vue'

export type ThemeMode = 'light' | 'dark'
const STORAGE_KEY = 'patrol-theme'

function readInitial(): ThemeMode {
  const v = localStorage.getItem(STORAGE_KEY)
  return v === 'dark' ? 'dark' : 'light'
}

const theme = ref<ThemeMode>(readInitial())

function apply(mode: ThemeMode) {
  const el = document.documentElement
  el.setAttribute('data-theme', mode)
  el.classList.toggle('dark', mode === 'dark')
}

// 模块加载时立即应用，避免首屏白屏闪烁
apply(theme.value)

export function initTheme() {
  apply(theme.value)
}

export function useTheme() {
  const isDark = computed(() => theme.value === 'dark')
  function setTheme(mode: ThemeMode) {
    theme.value = mode
    localStorage.setItem(STORAGE_KEY, mode)
    apply(mode)
  }
  function toggleTheme() {
    setTheme(theme.value === 'dark' ? 'light' : 'dark')
  }
  return { theme, isDark, setTheme, toggleTheme }
}
