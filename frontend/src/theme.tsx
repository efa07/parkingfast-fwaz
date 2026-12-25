import { useEffect, useState } from 'react'
import { Icon } from './icons'

const storageKey = 'parking:theme'
const darkPreference = '(prefers-color-scheme: dark)'

function currentTheme() {
  const theme = document.documentElement.dataset.theme
  if (theme === 'light' || theme === 'dark') return theme
  return window.matchMedia(darkPreference).matches ? 'dark' : 'light'
}

export function ThemeToggle({ labels = { light: 'Switch to light theme', dark: 'Switch to dark theme' } }: { labels?: { light: string; dark: string } }) {
  const [theme, setTheme] = useState(currentTheme)
  const next = theme === 'dark' ? 'light' : 'dark'

  useEffect(() => {
    const media = window.matchMedia(darkPreference)
    const onPreferenceChange = () => setTheme(currentTheme())
    const onStorage = (event: StorageEvent) => {
      if (event.key !== storageKey && event.key !== null) return
      if (event.newValue === 'light' || event.newValue === 'dark') {
        document.documentElement.dataset.theme = event.newValue
      } else {
        delete document.documentElement.dataset.theme
      }
      onPreferenceChange()
    }
    media.addEventListener('change', onPreferenceChange)
    window.addEventListener('storage', onStorage)
    return () => {
      media.removeEventListener('change', onPreferenceChange)
      window.removeEventListener('storage', onStorage)
    }
  }, [])

  function toggle() {
    document.documentElement.dataset.theme = next
    setTheme(next)
    try {
      window.localStorage.setItem(storageKey, next)
    } catch {
      // The theme still applies for this page when storage is blocked.
    }
  }

  return (
    <button className="icon-btn theme-toggle" type="button" aria-label={labels[next]} title={labels[next]} onClick={toggle}>
      <Icon name={next === 'light' ? 'sun' : 'moon'} size={18} />
    </button>
  )
}
