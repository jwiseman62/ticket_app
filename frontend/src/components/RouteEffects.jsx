import { useEffect } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'
import { observeReveals } from '../utils/reveal.js'

/*
 * Everything that has to happen when the route changes, in one place.
 *
 * This replaces ScrollToTop.jsx — it does that job unchanged and adds two
 * more. They live together because they are the same event: a route
 * changed, so put the page at the top, play it in, and start watching the
 * new content for reveals. Three components listening to the same
 * location would be three places to look when the order matters.
 *
 *   1. Scroll to the top of a newly pushed route.
 *   2. Flag .page-content so CSS can play the new page in.
 *   3. Re-arm the scroll reveals for whatever just mounted.
 *
 * Renders nothing.
 */
export default function RouteEffects() {
  const { pathname, hash } = useLocation()
  const navigationType = useNavigationType()

  /* ── 1. Scroll position ───────────────────────────────────────────
   *
   * A browser resets scroll when it loads a document. A single page
   * application never loads a second document, so the window keeps
   * whatever offset it had — click "Terms" in the landing footer and the
   * terms open 1,600px down.
   *
   * Links that appear to work are being saved by arithmetic, not by
   * correctness: the browser clamps the offset to the new page's maximum
   * scroll, so a short page lands at 0 by accident. Measured from the
   * footer at y=1621: /terms kept 1621, /pricing clamped to 170,
   * /register to 292, /login to 0. Make any of those pages taller and it
   * breaks again.
   *
   * POP is left alone deliberately. Going back to a list you had scrolled
   * halfway down should return you to where you were. */
  useEffect(() => {
    if (navigationType === 'POP') return

    if (hash) {
      const target = document.getElementById(decodeURIComponent(hash.slice(1)))
      if (target) {
        target.scrollIntoView()
        return
      }
    }

    // 'instant' rather than the default: with scroll-behavior: smooth set
    // anywhere this would animate a 1,600px journey while the new route
    // renders over the top of it.
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
  }, [pathname, hash, navigationType])

  /* ── 2. Play the new page in ──────────────────────────────────────
   *
   * A data attribute rather than a class so it cannot collide with
   * anything in styles.css, and it is removed once the animation has had
   * time to finish so a re-render never replays it mid-scroll.
   *
   * If .page-content is not found this does nothing at all, which is the
   * correct outcome — the page is already visible. */
  useEffect(() => {
    const shell = document.querySelector('.page-content')
    if (!shell) return undefined

    shell.setAttribute('data-route-state', 'entering')
    const done = window.setTimeout(() => {
      shell.removeAttribute('data-route-state')
    }, 400)

    return () => {
      window.clearTimeout(done)
      shell.removeAttribute('data-route-state')
    }
  }, [pathname])

  /* ── 3. Reveals ───────────────────────────────────────────────────
   *
   * Re-armed per route because the previous page's elements are gone.
   * The frame of delay lets the new route commit to the DOM first;
   * without it this queries the page that is on its way out. */
  useEffect(() => {
    let disconnect = () => {}
    const frame = requestAnimationFrame(() => {
      disconnect = observeReveals()
    })
    return () => {
      cancelAnimationFrame(frame)
      disconnect()
    }
  }, [pathname])

  return null
}