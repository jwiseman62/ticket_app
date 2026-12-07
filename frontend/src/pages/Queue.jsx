import { useParams, Link } from 'react-router-dom'
import useMediaQuery from '../hooks/useMediaQuery.js'
import Dashboard from './Dashboard.jsx'
import TicketDetail from './TicketDetail.jsx'
import EmptyState from '../components/EmptyState.jsx'

/*
 * The ticket queue, as one screen or two.
 *
 * On a wide screen the list sits on the left and the open ticket on the
 * right. Below that it behaves exactly as it did: the list is a page, a
 * ticket is a page, and following a ticket replaces the list.
 *
 * The URL stays in charge either way, and that matters. The detail pane
 * was originally pulled OUT of this list and given a route of its own so
 * a ticket could be linked to, bookmarked and opened in a new tab —
 * TicketDetail still says so at the top of the file. Putting the pane back
 * by holding the selected ticket in component state would quietly undo
 * that: the address bar would stop following what you were looking at.
 *
 * So there is no selection state here. /tickets/42 renders the detail,
 * beside the list or instead of it depending on the width, and the row
 * click handler in Dashboard still just navigates. Copy the URL at any
 * width and it opens the same ticket.
 *
 * The breakpoint is in JavaScript rather than CSS because this is a choice
 * about which components exist, not about how they look. Rendering both
 * trees and hiding one with CSS would make every ticket fetch twice.
 */

/** Below this the detail takes over the screen, as it does today. */
const SPLIT_AT = '(min-width: 1100px)'

export default function Queue() {
  const { id } = useParams()
  const split = useMediaQuery(SPLIT_AT)

  // Narrow: unchanged behaviour, one thing on screen at a time.
  if (!split) return id ? <TicketDetail /> : <Dashboard />

  return (
    <div className="queue-split">
      <div className="queue-list">
        <Dashboard />
      </div>

      <aside className="queue-detail" aria-live="polite">
        {id ? (
          <TicketDetail />
        ) : (
          <div className="queue-detail-empty">
            <EmptyState
              icon="🎫"
              title="Nothing open"
              body="Pick a ticket from the queue and it opens here. The address bar follows, so you can link to whatever you are looking at."
              action={<Link to="/new" className="btn btn-primary">Raise a ticket</Link>}
            />
          </div>
        )}
      </aside>
    </div>
  )
}