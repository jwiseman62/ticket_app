/*
 * Reveal-on-scroll, retrofitted by selector.
 *
 * The usual way to do this is a <Reveal> component wrapped around each
 * thing you want revealed. That is more explicit, and it is the right
 * shape if you are writing the pages at the same time. Here it would mean
 * editing seventeen pages to add a wrapper that does nothing but add a
 * class, so this walks the document instead and tags what it finds.
 *
 * The trade is worth naming: a selector list can go stale if a class is
 * renamed, and nothing will tell you. The failure is benign — the element
 * simply never animates — and TARGETS below is the single place to look.
 */

/* What gets revealed, in the order the eye meets it.
 *
 * Deliberately NOT everything. Revealing every card on every page is the
 * thing that makes a site feel like a template: by the third section the
 * reader has learned that nothing is actually happening and starts to
 * resent waiting for it. These are the marketing surfaces, where a reader
 * is being introduced to something, plus the dashboard tiles, which are
 * genuinely new information each time you arrive.
 *
 * The queue is pointedly absent. Somebody opening a ticket list at nine
 * in the morning wants the list, not a performance. */
const TARGETS = [
  '.about-section',
  '.features-section',
  '.feature-card',
  '.how-section',
  '.step',
  '.cta-section',
  '.plan-card',
  '.hero-stat',
  '.stat-card',
]

/* The root is the viewport, unshrunk, and the threshold is zero: an
 * element reveals the instant any part of it is on screen.
 *
 * This started as '0px 0px -12% 0px', to hold each section back until it
 * was properly in view rather than peeking over the edge. It looked
 * better and it was wrong. A negative bottom margin shrinks the box an
 * element has to enter, so anything that comes to rest inside that
 * bottom 12% — which is where the last elements on a page sit once you
 * have scrolled as far as the page goes — can never intersect it. Three
 * elements on the landing page stayed at opacity 0 permanently.
 *
 * An element you can see has intersected the real viewport, so with no
 * negative margin, "visible but never revealed" is not a state that
 * exists. Any anticipation effect is not worth a class of bug whose
 * symptom is invisible content. */
const ROOT_MARGIN = '0px'

/* Past this many in one group the delay stops growing. Without a cap, the
 * eleventh card waits 770ms for no reason anyone can see. */
const MAX_STAGGER = 6

/**
 * Tag matching elements and reveal them as they enter the viewport.
 * Returns a cleanup function; safe to call repeatedly.
 */
export function observeReveals(root = document) {
  // No observer, or motion is unwanted: leave every element exactly as it
  // is. Nothing has been hidden at this point, so doing nothing is the
  // correct and complete fallback.
  if (typeof IntersectionObserver === 'undefined') return () => {}
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return () => {}

  const elements = []
  for (const selector of TARGETS) {
    const found = root.querySelectorAll(selector)
    found.forEach((el, i) => {
      if (el.dataset.revealBound) return
      el.dataset.revealBound = '1'
      el.style.setProperty('--i', String(Math.min(i, MAX_STAGGER)))
      elements.push(el)
    })
  }
  if (!elements.length) return () => {}

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        entry.target.classList.add('is-visible')
        // One-way. A section that re-hides itself when you scroll back up
        // turns the page into a toy.
        observer.unobserve(entry.target)
      }
    },
    { rootMargin: ROOT_MARGIN, threshold: 0 },
  )

  const show = (el) => {
    el.classList.add('is-visible')
    observer.unobserve(el)
  }

  for (const el of elements) {
    const box = el.getBoundingClientRect()
    // On screen right now, or already scrolled past — someone arriving at
    // a saved scroll position should not have to scroll back up to make
    // the page appear.
    const onScreen = box.top < window.innerHeight && box.bottom > 0
    const above = box.bottom <= 0

    el.classList.add('reveal')
    if (onScreen || above) {
      // Next frame, so the browser paints the hidden state first and the
      // transition actually runs instead of being skipped.
      requestAnimationFrame(() => requestAnimationFrame(() => show(el)))
    } else {
      observer.observe(el)
    }
  }

  /* Safety net for content scrolled past rather than scrolled through.
   *
   * IntersectionObserver reports an element entering the viewport. Jump
   * from the top of a page to the bottom — End, a hash link, a restored
   * position, or just a fast flick on a trackpad — and an element in the
   * middle is never in the viewport at any moment the observer samples,
   * so it is never reported, and it stays at opacity 0 above you. That is
   * invisible content, which is a worse bug than no animation at all.
   *
   * Anything now above the viewport has been passed, so it is shown.
   * rAF-throttled, passive, and it removes itself once everything is
   * revealed, so it costs nothing on a page the reader has finished with. */
  let ticking = false
  const sweep = () => {
    ticking = false
    let remaining = 0
    for (const el of elements) {
      if (el.classList.contains('is-visible')) continue
      if (el.getBoundingClientRect().bottom <= 0) show(el)
      else remaining += 1
    }
    if (!remaining) window.removeEventListener('scroll', onScroll)
  }
  const onScroll = () => {
    if (ticking) return
    ticking = true
    requestAnimationFrame(sweep)
  }
  window.addEventListener('scroll', onScroll, { passive: true })

  return () => {
    observer.disconnect()
    window.removeEventListener('scroll', onScroll)
  }
}