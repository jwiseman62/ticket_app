import { defineConfig } from 'vitest/config'

/*
 * Vitest, configured separately from vite.config.js.
 *
 * Its own file rather than a `test` key on the Vite config for one
 * practical reason: vite.config.js carries the dev and preview proxies
 * that local development depends on, and the fewer reasons there are to
 * edit that file, the fewer chances to break getting the app running.
 *
 * `include` is narrowed deliberately. Vitest's default pattern picks up
 * any .test.js or .spec.js anywhere in the project, which also matches
 * e2e/smoke.spec.js — those are Playwright tests, they import
 * @playwright/test, and Vitest cannot run them. Left at the default,
 * `npm test` reports a permanently failing file while every actual test
 * passes, which is the worst available signal: a red tick that everyone
 * learns to ignore.
 *
 * The environment stays node because these are pure functions. Nothing
 * under test touches the DOM, so jsdom would be a dependency bought for
 * nothing. Add it the day a component test needs it.
 */
export default defineConfig({
  test: {
    include: ['src/**/*.{test,spec}.{js,jsx}'],
    exclude: ['e2e/**', 'node_modules/**', 'dist/**'],
    environment: 'node',
    reporters: process.env.CI ? ['default', 'github-actions'] : ['default'],
  },
})