import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

/* Everything under /api goes to the local FastAPI process.
 *
 * Shared by `vite dev` and `vite preview` below. Because the browser only
 * ever talks to the Vite origin, local development needs no CORS_ORIGINS
 * entry and no VITE_API_URL — the absolute URL is for deployed builds only.
 *
 * THE BACKEND MUST BE ON PORT 8000. That is the one piece of local setup
 * this config cannot do for you:
 *
 *     cd backend && uvicorn main:app --reload --port 8000
 */
const API_TARGET = 'http://127.0.0.1:8000'

const API_PROXY = {
  '/api': {
    // 127.0.0.1, not localhost, for the same reason as `host` below:
    // uvicorn binds 127.0.0.1, and a Node proxy resolving "localhost"
    // tries ::1 first.
    target: API_TARGET,
    rewrite: (path) => path.replace(/^\/api/, ''),
    changeOrigin: true,

    /* Say what went wrong in the browser, not only in this terminal.
     *
     * When nothing is listening on 8000 the proxy answers with a bare 500
     * and an empty body. The page then shows whatever generic message the
     * caller falls back to — "Login failed" on the sign-in form — which
     * reads like the credentials were rejected, and sends you debugging
     * the application instead of starting the API. The real reason
     * (ECONNREFUSED) only appears in the terminal running Vite, which is
     * usually in another window.
     *
     * api.js surfaces `detail` from an error body, so putting the reason
     * there makes the page itself say what to do. */
    configure: (proxy) => {
      proxy.on('error', (err, _req, res) => {
        if (!res || typeof res.writeHead !== 'function' || res.headersSent) return
        res.writeHead(503, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({
          detail:
            `Can't reach the Tech Help API at ${API_TARGET} (${err.code || err.message}). `
            + 'Start it with: cd backend && uvicorn main:app --reload --port 8000',
        }))
      })
    },
  },
}

export default defineConfig({
  plugins: [react()],
  server: {
    // Vite rejects requests whose Host header it doesn't recognise. Reaching
    // the dev server over Tailscale means the Host is the machine's
    // <name>.<tailnet>.ts.net address, which would otherwise come back as
    // "Blocked request. This host is not allowed." The leading dot matches
    // any subdomain, and .ts.net names are only reachable from your tailnet.
    allowedHosts: ['.ts.net'],

    // Fail loudly instead of drifting. By default, if 5173 is busy Vite prints
    // "Port 5173 is in use, trying another one..." and starts on 5174 — while
    // `tailscale serve 5173` carries on pointing at 5173, which answers with a
    // 502 that looks like Tailscale is broken when it isn't.
    port: 5173,
    strictPort: true,

    // Bind IPv4 loopback explicitly. Vite's default is "localhost", which on
    // Node 17+ resolves to ::1 first, so the dev server ends up listening on
    // IPv6 only. `tailscale serve` proxies to http://127.0.0.1:<port> over
    // IPv4, finds nothing there, and returns a 502 that looks like Tailscale
    // is broken. Pinning to 127.0.0.1 keeps it loopback-only — Tailscale is
    // still the only way in from another device.
    host: '127.0.0.1',

    proxy: API_PROXY,
  },

  // `vite preview` serves the production build, and it is the only way to
  // check a build locally before pushing. Vite defaults preview.proxy to
  // server.proxy, so this line is not strictly required — it is here because
  // that default is easy to doubt, and doubting it sends you looking for a
  // bug in the application when the backend is simply not running.
  preview: {
    host: '127.0.0.1',
    proxy: API_PROXY,
  },
})