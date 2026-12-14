/* Tech Help — service worker.
 *
 * Deliberately conservative. The usual way a service worker ruins a
 * deployed single-page app is cache-first on the HTML: you ship a new
 * build, Vercel serves new hashed bundles, and returning visitors keep
 * getting yesterday's index.html pointing at files that no longer exist.
 * The page then fails in a way that looks like a server outage and that
 * the person cannot clear by reloading.
 *
 * So: network first, always. The cache exists only to answer when the
 * network does not, which is the one thing a plain web page cannot do
 * and the only reason this file is here at all. A visitor on a train
 * gets the shell and a useful message instead of the browser's dinosaur.
 *
 * What is never cached:
 *   - anything under /api, because a stale ticket is worse than no
 *     ticket, and a cached 200 for somebody else's session would be a
 *     great deal worse than that
 *   - anything that is not a GET
 *   - anything cross-origin
 */

const VERSION = 'v1'
const CACHE = `tech-help-${VERSION}`

// Just enough to render something recognisable with no network.
const SHELL = ['/', '/icon-192.png', '/manifest.webmanifest']

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      // A failed precache must not leave the worker uninstalled forever;
      // the fetch handler below copes fine with an empty cache.
      .catch(() => undefined)
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names.filter((n) => n.startsWith('tech-help-') && n !== CACHE)
             .map((n) => caches.delete(n)),
      ))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return

  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api')) return

  event.respondWith((async () => {
    try {
      const fresh = await fetch(request)

      // Only successful, non-partial, basic responses are worth keeping.
      if (fresh && fresh.status === 200 && fresh.type === 'basic') {
        const copy = fresh.clone()
        caches.open(CACHE).then((cache) => cache.put(request, copy))
      }
      return fresh
    } catch {
      const cached = await caches.match(request)
      if (cached) return cached

      // An SPA route that was never visited still has to render
      // something, and index.html is the whole application.
      if (request.mode === 'navigate') {
        const shell = await caches.match('/')
        if (shell) return shell
      }

      return new Response(
        'You appear to be offline, and this page has not been opened '
        + 'on this device before.',
        { status: 503, headers: { 'Content-Type': 'text/plain' } },
      )
    }
  })())
})