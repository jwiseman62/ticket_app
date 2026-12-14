/* Installed-app behaviour: the service worker, and the status bar colour.
 *
 * Kept in its own module rather than added to ThemeContext so that the
 * whole feature is two files plus a manifest — deleting this import and
 * public/ removes every trace of it.
 */

/* ── The status bar ──────────────────────────────────────────────────
 *
 * Once the app is launched from the Home Screen there is no browser
 * chrome, so the strip at the top of the phone is painted with
 * <meta name="theme-color">. A single fixed value is wrong half the
 * time: the application's theme is a choice the person made, not
 * something the operating system knows, so the OS-level
 * prefers-color-scheme media attribute on that tag cannot answer it
 * either.
 *
 * Instead the tag follows the `data-theme` attribute that ThemeContext
 * already sets on <html>. An observer rather than a subscription,
 * because this file should not need to know how the theme is managed —
 * only what the result is.
 */
const BAR = { dark: '#060B18', light: '#F3F6FC' }

function syncThemeColour() {
  const theme = document.documentElement.getAttribute('data-theme')
  const colour = BAR[theme] || BAR.dark

  let tag = document.querySelector('meta[name="theme-color"]')
  if (!tag) {
    tag = document.createElement('meta')
    tag.name = 'theme-color'
    document.head.appendChild(tag)
  }
  if (tag.content !== colour) tag.content = colour
}

syncThemeColour()
new MutationObserver(syncThemeColour).observe(document.documentElement, {
  attributes: true,
  attributeFilter: ['data-theme'],
})

/* ── The service worker ──────────────────────────────────────────────
 *
 * Registered only in production. In development it would sit between
 * Vite and the browser and serve yesterday's module graph, which
 * presents as "my change did nothing" — an afternoon lost to a cache
 * nobody remembered installing.
 *
 * Registration waits for load so it never competes with the first
 * render for bandwidth.
 */
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      // An unregistered worker costs the offline fallback and nothing
      // else, so there is nothing here worth interrupting anyone over.
    })
  })
} else if ('serviceWorker' in navigator) {
  // Someone who ran a production build locally once will otherwise keep
  // that worker in front of the dev server indefinitely.
  navigator.serviceWorker.getRegistrations()
    .then((regs) => regs.forEach((r) => r.unregister()))
    .catch(() => undefined)
}

/* ── Installed or not ────────────────────────────────────────────────
 *
 * Exposed as an attribute so CSS can treat the installed app slightly
 * differently from the same pages in a browser tab — see the
 * display-mode rules in styles.css.
 */
const standalone = window.matchMedia('(display-mode: standalone)').matches
  || window.navigator.standalone === true

if (standalone) document.documentElement.setAttribute('data-standalone', '')