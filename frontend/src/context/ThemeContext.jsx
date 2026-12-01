import { createContext, useContext, useState, useEffect, useCallback } from 'react'

const ThemeContext = createContext(null)

const STORAGE_KEY = 'theme'

/* Stored in place of a theme name by useSystemTheme(). A distinct value
   rather than an absent key, because an absent key now means "dark". */
const FOLLOW_SYSTEM = 'system'

/* Read the stored choice, or fall back to dark.
 *
 * Dark is the product's own default rather than the operating system's
 * preference: it is what the interface was designed in, and a first-time
 * visitor on a light-themed machine should still see it that way. Someone
 * who prefers light picks it once and that choice is kept forever —
 * useSystemTheme() below hands control back to the OS for anyone who
 * would rather follow it.
 *
 * Must stay in step with the inline script in index.html, which runs the
 * same decision before first paint so the page never flashes. */
function initialTheme() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // localStorage can throw in private browsing modes
  }
  return 'dark'
}

export function ThemeProvider({ children }) {
  const [theme, setTheme] = useState(initialTheme)

  // Apply the theme to <html> so CSS variables cascade everywhere
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    try {
      // Don't overwrite "system" with the theme it happens to resolve to —
      // that would silently turn following the OS into a fixed choice.
      if (localStorage.getItem(STORAGE_KEY) !== FOLLOW_SYSTEM) {
        localStorage.setItem(STORAGE_KEY, theme)
      }
    } catch {
      // ignore write failures
    }
  }, [theme])

  /* Follow the OS only for someone who asked to.
   *
   * This used to key off "no stored choice", which worked while no choice
   * meant "follow the OS". It no longer does — no choice now means dark —
   * so following the OS is its own stored value. */
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')

    const onChange = (e) => {
      let following = false
      try {
        following = localStorage.getItem(STORAGE_KEY) === FOLLOW_SYSTEM
      } catch {
        following = false
      }
      if (following) setTheme(e.matches ? 'dark' : 'light')
    }

    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  const toggleTheme = useCallback(() => {
    setTheme((t) => {
      const next = t === 'dark' ? 'light' : 'dark'
      // Picking a side ends "follow the OS".
      try { localStorage.setItem(STORAGE_KEY, next) } catch { /* ignore */ }
      return next
    })
  }, [])

  /** Forget the manual choice and go back to following the OS. */
  const useSystemTheme = useCallback(() => {
    try {
      localStorage.setItem(STORAGE_KEY, FOLLOW_SYSTEM)
    } catch {
      // ignore
    }
    const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches
    setTheme(prefersDark ? 'dark' : 'light')
  }, [])

  return (
    <ThemeContext.Provider value={{ theme, setTheme, toggleTheme, useSystemTheme }}>
      {children}
    </ThemeContext.Provider>
  )
}

export const useTheme = () => useContext(ThemeContext)