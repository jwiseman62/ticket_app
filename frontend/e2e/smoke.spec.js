import { test, expect } from '@playwright/test'

/*
 * The handful of paths that must never break.
 *
 * Chosen from what has actually gone wrong in this project rather than
 * from a coverage target. Every test here corresponds to a real bug:
 *
 *   - the queue and the ticket lifecycle, because that is the product;
 *   - horizontal overflow, because a users table 180px too wide once
 *     dragged the whole document sideways and broke the navbar on every
 *     page at once;
 *   - scroll position on navigation, because footer links used to open
 *     pages 1,600px down;
 *   - the catch-all route, because a missing route used to look exactly
 *     like a redirect to the home page.
 *
 * Deliberately shallow. Unit tests cover logic; these answer "is the
 * application standing up and can a person get through it".
 */

const DEMO = { company: 'Northwind Traders', user: 'demo.admin', password: 'demo1234' }

async function signIn(page, who = DEMO) {
  await page.goto('/login')
  const company = page.locator('#company')
  if (await company.count()) await company.fill(who.company)
  await page.locator('#username').fill(who.user)
  await page.locator('#password').fill(who.password)
  await page.getByRole('button', { name: /sign in|log in/i }).click()
  await expect(page).toHaveURL(/\/(dashboard|welcome)/, { timeout: 20_000 })
}

/** scrollWidth beyond the viewport is the signature of the layout bug. */
async function horizontalOverflow(page) {
  return page.evaluate(() => {
    const d = document.documentElement
    return d.scrollWidth - d.clientWidth
  })
}

test('the landing page renders and offers a way in', async ({ page }, testInfo) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()

  // Below the collapse breakpoint the nav links live inside the menu, so
  // "Sign In" is in the DOM but hidden until the hamburger is pressed.
  // Asserting it is visible passes on a desktop and fails on a phone for
  // a reason that is not a bug.
  const signIn = page.locator('a[href="/login"]').first()
  await expect(signIn).toHaveCount(1)

  if (testInfo.project.name === 'mobile') {
    const hamburger = page.locator('.navbar-hamburger')
    await expect(hamburger).toBeVisible()
    await hamburger.click()
    await expect(signIn).toBeVisible()
  } else {
    await expect(signIn).toBeVisible()
  }

  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1)
})

test('a person can sign in and reach the queue', async ({ page }) => {
  await signIn(page)
  await page.goto('/tickets')
  await expect(page.locator('.tl-row, .ticket-row').first()).toBeVisible()
})

test('a ticket can be raised through the guided flow', async ({ page }) => {
  // /new is a four-step wizard — category, questions, details, done — not
  // a single form. An earlier version of this test looked for #title on
  // the first screen and timed out waiting for a field that appears two
  // steps later.
  await signIn(page)
  await page.goto('/new')

  await page.locator('.category-card').first().click()

  // The questions are optional; Continue is always available.
  await page.getByRole('button', { name: /Continue/ }).click()

  const title = `E2E smoke ${Date.now()}`
  await page.locator('#title').fill(title)
  await page.locator('#desc').fill('Raised by the end-to-end smoke test.')

  await page.getByRole('button', { name: /Review & Submit/ }).click()
  await page.getByRole('button', { name: /Yes, submit it/ }).click()

  // The ticket exists and the queue shows it.
  await page.goto('/tickets')
  await expect(page.getByText(title).first()).toBeVisible({ timeout: 15_000 })
})

test('footer links open at the top of the page, not halfway down', async ({ page }) => {
  // The bug: a single-page app never reloads the document, so the window
  // keeps its scroll offset across a route change.
  await page.goto('/')
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
  const from = await page.evaluate(() => Math.round(window.scrollY))
  test.skip(from < 200, 'landing page is too short here to exercise this')

  await page.locator('.landing-footer a[href="/terms"]').first().click()
  await expect(page).toHaveURL(/\/terms/)
  await expect
    .poll(() => page.evaluate(() => Math.round(window.scrollY)), { timeout: 5_000 })
    .toBeLessThanOrEqual(1)
})

test('an unknown URL says so instead of redirecting home', async ({ page }) => {
  await page.goto('/this-route-does-not-exist')
  await expect(page).toHaveURL(/this-route-does-not-exist/)
  await expect(page.getByText(/doesn't exist|not found/i).first()).toBeVisible()
})

test('no page scrolls sideways', async ({ page }) => {
  await signIn(page)
  for (const path of ['/dashboard', '/tickets', '/kb', '/admin', '/profile', '/pricing']) {
    await page.goto(path)
    await page.waitForLoadState('networkidle')
    const overflow = await horizontalOverflow(page)
    expect(overflow, `${path} is ${overflow}px wider than the viewport`).toBeLessThanOrEqual(1)
  }
})

test('the Enterprise plan leads to the enquiry form', async ({ page }) => {
  await page.goto('/pricing')
  await page.locator('a[href="/contact-sales"]').first().click()
  await expect(page).toHaveURL(/\/contact-sales/)
  await expect(page.locator('form')).toBeVisible()
})

// The profile page spent a while with exactly one link pointing at it — the
// username in the toolbar — which the collapsed navbar hides. That made the
// account page unreachable on a phone without anyone noticing, so this test
// asserts the route exists from the UI at whatever width is running.
test('the account page is reachable by clicking, at any width', async ({ page }) => {
  await signIn(page)
  await page.goto('/dashboard')
  await page.waitForLoadState('networkidle')

  const burger = page.locator('.navbar-hamburger')
  if (await burger.isVisible()) await burger.click()

  const link = page.locator('a[href="/profile"]:visible').first()
  await expect(link, 'no visible link to /profile').toBeVisible()
  await link.click()
  await expect(page).toHaveURL(/\/profile/)
})

// The navbar spent a long time overlapping itself between 1025px and
// 1350px: the links slid underneath the account block instead of pushing
// the page wider, so "no page scrolls sideways" above passed throughout.
// Nothing is measured here but the gap between the last link and the
// account block, at the widths real laptops actually use.
test('the navbar does not overlap itself at laptop widths', async ({ page }) => {
  await signIn(page)
  await page.goto('/dashboard')
  await page.waitForLoadState('networkidle')

  for (const width of [1512, 1440, 1366, 1300, 1280, 1201]) {
    await page.setViewportSize({ width, height: 860 })
    await page.waitForTimeout(150)

    const gap = await page.evaluate(() => {
      const links = document.querySelector('.navbar-links')
      const right = document.querySelector('.navbar-right')
      if (!links || !right) return null
      const shown = [...links.children]
        .filter((el) => getComputedStyle(el).display !== 'none')
      if (!shown.length) return null          // collapsed; not this test's job
      const last = shown[shown.length - 1].getBoundingClientRect()
      return Math.round(right.getBoundingClientRect().left - last.right)
    })

    if (gap === null) continue
    expect(gap, `nav links overlap the account block by ${-gap}px at ${width}px`)
      .toBeGreaterThanOrEqual(0)
  }
})

// Recovery is reachable without signing in, and says something useful
// even on a deployment with no mail provider — which is how the demo
// runs, so this is the state a visitor actually meets.
test('account recovery is reachable from the sign-in page', async ({ page }) => {
  await page.goto('/login')
  await page.waitForLoadState('networkidle')

  for (const [href, heading] of [
    ['/forgot-password', /reset your password/i],
    ['/forgot-username', /find your username/i],
  ]) {
    await page.goto('/login')
    await page.waitForLoadState('networkidle')

    const link = page.locator(`a[href="${href}"]`).first()
    await expect(link, `no link to ${href} on the sign-in page`).toBeVisible()
    await link.click()

    await expect(page).toHaveURL(new RegExp(href))
    await expect(page.locator('h1')).toHaveText(heading)
    // Either a form to fill in, or an explanation of why there isn't one.
    const usable = await page.locator('form, .alert-warn').count()
    expect(usable, 'the page offers neither a form nor an explanation')
      .toBeGreaterThan(0)
  }
})

/*
 * A <td> set to `display: flex` is not a table cell any more, so it stops
 * stretching to the height of its row and sits at the top of it. That is
 * invisible while every row is the same single-line height, which is why
 * it survived: it only showed on the one row that is taller, the signed
 * -in admin's, whose name cell carries a "YOU" badge. Reset PW sat 8.6px
 * above the dropdowns beside it.
 *
 * The assertion is deliberately geometric rather than a snapshot. What
 * matters is the relationship between two boxes, and a screenshot test
 * would fail on every unrelated restyle while missing the next cell that
 * is quietly made a flex container.
 */
test('row actions stay centred, including on a taller row', async ({ page }) => {
  // Below 860px the table is rebuilt as cards and the actions take a line
  // of their own, on purpose. There is no row to be centred in there, so
  // the measurement is meaningless rather than failing.
  test.skip(
    (page.viewportSize()?.width ?? 0) <= 860,
    'the narrow card layout stacks the actions deliberately',
  )

  await signIn(page)
  await page.goto('/admin')
  await page.waitForLoadState('networkidle')
  await expect(page.locator('.users-table tbody tr').first()).toBeVisible()

  const rows = await page.evaluate(() =>
    [...document.querySelectorAll('.users-table tbody tr')].map((tr) => {
      const select = tr.querySelector('select')
      const button = tr.querySelector('.user-actions .btn')
      if (!select || !button) return null
      const mid = (el) => {
        const b = el.getBoundingClientRect()
        return b.top + b.height / 2
      }
      return {
        name: tr.querySelector('td')?.innerText.trim().split('\n')[0],
        height: tr.getBoundingClientRect().height,
        offset: mid(button) - mid(select),
      }
    }).filter(Boolean))

  expect(rows.length, 'no rows to measure').toBeGreaterThan(1)

  for (const row of rows) {
    expect(
      Math.abs(row.offset),
      `${row.name}: action button is ${row.offset.toFixed(1)}px off the ` +
      `centre of its ${row.height.toFixed(0)}px row`,
    ).toBeLessThan(2)
  }

  // Guard the guard: if every row were the same height the test could
  // pass while the bug was still there, so assert the tall row exists.
  const tallest = Math.max(...rows.map((r) => r.height))
  const shortest = Math.min(...rows.map((r) => r.height))
  expect(
    tallest - shortest,
    'no row is taller than the others, so this test proves nothing — ' +
    'the "YOU" badge on the signed-in admin used to make one',
  ).toBeGreaterThan(8)
})