import { useEffect, useRef, useState } from 'react'

/*
 * A number that counts up to its value.
 *
 * Three things keep this from being the cheap version:
 *
 *   It never animates from nothing to nothing. A zero stays a zero, with
 *   no 400ms of suspense before the dashboard admits there are no overdue
 *   tickets.
 *
 *   It animates on arrival, not on every change. When a figure updates
 *   because a ticket was closed, it snaps — a count that rolls from 7 to
 *   6 over half a second reads as the system being unsure.
 *
 *   It respects reduced motion by rendering the final value immediately,
 *   not by counting faster.
 *
 * The width is held steady by tabular numerals, set in styles.motion.css.
 * Without those the tile jitters as digit widths change, which is what
 * makes most count-ups look broken.
 */
export default function CountUp({ value, duration = 650 }) {
  const target = Number(value)
  const safe = Number.isFinite(target) ? target : 0

  // Anything that is not a number, or is zero, is not worth animating.
  const shouldAnimate =
    Number.isFinite(target) &&
    safe > 0 &&
    !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

  const [shown, setShown] = useState(shouldAnimate ? 0 : safe)
  const hasRun = useRef(false)

  useEffect(() => {
    if (!shouldAnimate || hasRun.current) {
      // Later changes land immediately: this is a figure being corrected,
      // not a figure being introduced.
      setShown(safe)
      return undefined
    }

    let raf = 0
    const started = performance.now()

    const tick = (now) => {
      const t = Math.min(1, (now - started) / duration)
      // Decelerating, so it settles rather than stopping dead.
      const eased = 1 - Math.pow(1 - t, 3)
      setShown(Math.round(safe * eased))
      if (t < 1) {
        raf = requestAnimationFrame(tick)
      } else {
        // Marked done only on reaching the end, never on starting.
        //
        // Setting it up front looks equivalent and is not. StrictMode runs
        // every effect twice in development — mount, clean up, mount again
        // — so the first run would set the flag, the cleanup would cancel
        // its frame, and the second run would find the flag already set
        // and snap straight to the final number. The animation then works
        // in a production build and never once in development, which is
        // the worst possible place for it to differ.
        hasRun.current = true
      }
    }

    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [safe, duration, shouldAnimate])

  // Not a number at all (a dash, say) — pass it straight through.
  if (!Number.isFinite(target)) return <>{value}</>

  return <span className="count-up">{shown}</span>
}