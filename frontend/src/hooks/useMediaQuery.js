import { useEffect, useState } from 'react'

/**
 * Subscribe to a media query.
 *
 * Used where a layout decision has to be made in JavaScript rather than in
 * CSS — specifically, whether to render the ticket detail as a pane beside
 * the queue or as a page of its own. CSS can hide and show, but it cannot
 * decide which component tree to build, and building both and hiding one
 * would mean every ticket fetching twice.
 *
 * Prefer a CSS media query to this wherever CSS can do the job.
 */
export default function useMediaQuery(query) {
  const [matches, setMatches] = useState(
    // Guard for environments without matchMedia so a test renderer or a
    // server render falls back to the narrow layout, which works everywhere.
    () => (typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia(query).matches
      : false),
  )

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return undefined
    const mq = window.matchMedia(query)

    // Re-read on subscribe: the width can change between first render and
    // this effect, and missing that leaves the layout one resize behind.
    setMatches(mq.matches)

    const onChange = (e) => setMatches(e.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [query])

  return matches
}