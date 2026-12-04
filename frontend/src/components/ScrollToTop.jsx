import { useEffect } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

/*
 * Put every new page at the top.
 *
 * A browser resets the scroll position when it loads a document. A single
 * page application never loads a second document — React swaps the route's
 * component and the window keeps whatever offset it had. Click "Terms" in
 * the footer of the landing page and you are 1,600px down when the terms
 * render, so the page opens somewhere in the middle of itself.
 *
 * It looks like only some links are broken, because the ones that appear
 * fine are being saved by arithmetic rather than by anything correct: the
 * browser clamps the offset to the new page's maximum scroll, so a page
 * shorter than the window lands at 0 by accident. Measured on the landing
 * page at 1280x800, from the footer at y=1621:
 *
 *     /terms      ->  1621   (tall enough to keep all of it)
 *     /pricing    ->   170   (clamped to its maximum)
 *     /register   ->   292   (clamped to its maximum)
 *     /login      ->     0   (too short to scroll at all)
 *
 * So /login only behaved because it had nothing to scroll. Any change that
 * makes a page taller turns a "working" link back into a broken one, which
 * is why these appear and disappear as the design changes.
 *
 * Two things this deliberately does NOT do:
 *
 *   Back and forward are left alone. Returning to a list you had scrolled
 *   halfway down should put you back where you were, not at the top. That
 *   is what the browser tries to do on a POP, and jumping to the top would
 *   be a second bug wearing the first one's clothes.
 *
 *   A #hash in the URL wins. Someone following a link to a section of the
 *   terms wants that section, not the top of the page.
 */
export default function ScrollToTop() {
  const { pathname, hash } = useLocation()
  const navigationType = useNavigationType()

  useEffect(() => {
    // POP is the back/forward button restoring a previous entry.
    if (navigationType === 'POP') return

    if (hash) {
      // The target may not be mounted on the first frame after a route
      // change, so fall through to the top if it isn't there.
      const target = document.getElementById(decodeURIComponent(hash.slice(1)))
      if (target) {
        target.scrollIntoView()
        return
      }
    }

    // 'instant', not the default: with scroll-behavior: smooth set anywhere
    // on the page this would otherwise animate a 1,600px journey while the
    // new route renders over the top of it.
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
  }, [pathname, hash, navigationType])

  return null
}