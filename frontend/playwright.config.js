import { defineConfig, devices } from '@playwright/test'

/*
 * End-to-end smoke tests.
 *
 * Playwright starts both servers itself and waits for each to answer
 * before any test runs. Doing it here rather than in the CI workflow
 * means `npx playwright test` behaves identically on a laptop and on a
 * runner, and there is no sleep-and-hope in a YAML file.
 *
 * The API gets its own throwaway SQLite database seeded with the demo
 * companies, so a run never touches a real one and never depends on what
 * a previous run left behind.
 */
// Must match the proxy target in vite.config.js — the built app talks to
// /api, and the preview server forwards that to this port.
const API_PORT = 8000
const WEB_PORT = 4173

export default defineConfig({
  testDir: './e2e',
  // CI runners are slower and noisier than a laptop.
  timeout: process.env.CI ? 60_000 : 30_000,
  expect: { timeout: process.env.CI ? 10_000 : 5_000 },
  fullyParallel: false,          // one seeded database, shared
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : [['list']],

  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },

  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
    // The mobile project exists because most of the layout bugs this
    // project has had were only visible on a phone.
    //
    // Chromium at a phone's size rather than devices['iPhone 14'], which
    // selects WebKit: it doubles the browser download in CI, and what is
    // being checked here is layout at 390px, not Safari's engine. Worth
    // adding a real WebKit project the day something breaks only there.
    {
      name: 'mobile',
      use: {
        ...devices['iPhone 14'],
        browserName: 'chromium',
        defaultBrowserType: 'chromium',
      },
    },
  ],

  webServer: [
    {
      // Seed first: create_all() builds the schema but the demo accounts
      // the tests sign in as come from seed_demo. The rm keeps a run from
      // inheriting whatever the last one left behind.
      command:
        'cd ../backend && rm -f e2e.db && python seed_demo.py && '
        + 'python -m uvicorn main:app --host 127.0.0.1 --port ' + API_PORT,
      url: `http://127.0.0.1:${API_PORT}/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: {
        DEMO_MODE: 'true',
        DATABASE_URL: 'sqlite:///./e2e.db',
        SECRET_KEY: 'e2e-secret-not-used-anywhere-real',
      },
    },
    {
      // Built, not dev: a production build is what actually ships, and
      // it is the build that has caught problems here before.
      command: `npm run build && npm run preview -- --port ${WEB_PORT} --strictPort`,
      url: `http://127.0.0.1:${WEB_PORT}/`,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
      env: {
        // Empty so the app falls back to /api, which vite.config.js
        // proxies to the API above.
        VITE_API_URL: '',
      },
    },
  ],
})