import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import * as api from '../api.js'
import EmptyState from '../components/EmptyState.jsx'
import { SkeletonStatCards } from '../components/Skeleton.jsx'
import AnnouncementBanner from '../components/AnnouncementBanner.jsx'
import { smartTime, fullTimestamp } from '../utils/dates.js'
import { ticketRef } from '../utils/tickets.js'

// ── Sub-components ────────────────────────────────────────────────── //

/* A figure and what it counts.
 *
 * `tone` names a meaning rather than a colour, and the stylesheet decides
 * what that looks like in each theme. The previous version took a hex
 * string per tile and passed it straight to an inline style, so the six
 * tiles were painted in six hard-coded light-theme colours that stayed
 * exactly the same when the page went dark.
 *
 * Only three tones carry colour. Total, Closed and Archived are counts,
 * not states — nothing is wrong with them and nothing is waiting on them,
 * so they are set in the ordinary text colour. Spending a colour on them
 * would cost the colours that mean something. */
function StatCard({ label, value, tone = 'neutral', note, to }) {
  const body = (
    <>
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {note && <div className="stat-note">{note}</div>}
    </>
  )
  const cls = `stat-card tone-${tone}`
  // A tile that stands for a place you can go should take you there.
  return to ? <Link to={to} className={cls}>{body}</Link> : <div className={cls}>{body}</div>
}

/** "24 hours" reads better than "1 day" for the usual one-day window. */
function graceLabel(days) {
  if (!days || days < 1) return 'once closed'
  if (days === 1) return 'last 24 hours'
  return `last ${days} days`
}

function BarChart({ data, colorMap }) {
  const max = Math.max(...data.map((d) => d.value), 1)
  return (
    <div className="bar-chart">
      {data.map(({ label, value }) => (
        <div key={label} className="bar-row">
          <span className="bar-label">{label}</span>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{
                width:      `${(value / max) * 100}%`,
                background: colorMap[label] ?? 'var(--primary)',
              }}
            />
          </div>
          <span className="bar-count">{value}</span>
        </div>
      ))}
    </div>
  )
}

// ── Helpers ───────────────────────────────────────────────────────── //

/* Bar colours, as theme variables rather than literals.
 *
 * These were hex strings fixed at the light palette, so on a dark page the
 * charts were drawn in colours that belonged to a different design. Going
 * through the variables means a bar and the badge for the same status are
 * necessarily the same colour, in both themes, forever. */
const STATUS_COLORS = {
  Open: 'var(--primary)',
  'In Progress': 'var(--prio-med)',
  Closed: 'var(--text-faint)',
}
const PRIORITY_COLORS = {
  High: 'var(--prio-high)',
  Medium: 'var(--prio-med)',
  Low: 'var(--prio-low)',
}

// ── Page ─────────────────────────────────────────────────────────── //

export default function Home() {
  const { user }              = useAuth()
  const [stats,   setStats]   = useState(null)
  const [loading, setLoading] = useState(true)
  const [error,   setError]   = useState('')

  useEffect(() => {
    api.getStats()
      .then(setStats)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  if (loading) {
    return (
      <div className="home-page">
        <div className="home-header">
          <div><h1 className="home-title">Loading…</h1></div>
        </div>
        <SkeletonStatCards />
      </div>
    )
  }
  if (error)   return <div className="alert alert-error page-error">{error}</div>

  const statusData   = Object.entries(stats.by_status).map(([label, value]) => ({ label, value }))
  const priorityData = Object.entries(stats.by_priority).map(([label, value]) => ({ label, value }))

  return (
    <div className="home-page">

      {/* Announcements sit above everything, including the greeting: an
          "email is down" notice is the first thing someone needs to see, not
          the second. Renders nothing when there's nothing to say. */}
      <AnnouncementBanner />

      {/* Header */}
      <div className="home-header">
        <div>
          <h1 className="home-title">Welcome back, {user.name}</h1>
          <p className="home-subtitle">Here's what's happening with your tickets today.</p>
        </div>
        <Link to="/new" className="btn btn-primary">＋ New Ticket</Link>
      </div>

      {/* Stat cards */}
      <div className="stat-cards">
        <StatCard label="Total" value={stats.total} />
        <StatCard label="Open" value={stats.by_status.Open} tone="open" />
        <StatCard
          label="In Progress" value={stats.by_status['In Progress']}
          tone="progress"
        />
        <StatCard
          label="Closed" value={stats.by_status.Closed}
          note={graceLabel(stats.grace_days)}
        />
        <StatCard
          label="Archived" value={stats.archived ?? 0}
          note="searchable"
          to="/archive"
        />
        <StatCard
          label="Overdue" value={stats.overdue}
          tone={stats.overdue > 0 ? 'overdue' : 'clear'}
          note={stats.overdue > 0 ? 'needs attention' : 'none late'}
        />
      </div>

      {/* Charts */}
      <div className="charts-row">
        <div className="chart-card">
          <h2 className="chart-title">By Status</h2>
          <BarChart data={statusData} colorMap={STATUS_COLORS} />
        </div>
        <div className="chart-card">
          <h2 className="chart-title">By Priority</h2>
          <BarChart data={priorityData} colorMap={PRIORITY_COLORS} />
        </div>
      </div>

      {/* Recent tickets */}
      <div className="recent-card">
        <div className="recent-header">
          <h2 className="chart-title">Recent Tickets</h2>
          <Link to="/tickets" className="btn btn-secondary btn-sm">View All →</Link>
        </div>

        {stats.recent.length === 0 ? (
          <EmptyState
            icon="📋"
            title="No tickets yet"
            body="Once someone files a ticket it'll appear here, newest first."
            action={<Link to="/new" className="btn btn-sm btn-primary">File a ticket</Link>}
          />
        ) : (
          <>
            {/* Desktop table */}
            <table className="recent-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Title</th>
                  <th>Status</th>
                  <th>Priority</th>
                  <th>Requester</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {stats.recent.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <Link to={`/tickets/${t.id}`} className="ticket-link">{ticketRef(t)}</Link>
                    </td>
                    <td className="recent-title">{t.title}</td>
                    <td>
                      <span className={`badge badge-status-${t.status.replace(' ', '-').toLowerCase()}`}>
                        {t.status}
                      </span>
                    </td>
                    <td>
                      <span className={`badge badge-prio-${t.priority.toLowerCase()}`}>
                        {t.priority}
                      </span>
                    </td>
                    <td>{t.requester}</td>
                    <td className="text-muted" title={fullTimestamp(t.updated_at)}>
                      {smartTime(t.updated_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            {/* Mobile cards */}
            <div className="recent-mobile">
              {stats.recent.map((t) => (
                <Link to={`/tickets/${t.id}`} key={t.id} className="recent-mobile-card">
                  <div className="recent-mobile-top">
                    <span className="ticket-id">{ticketRef(t)}</span>
                    <span className={`badge badge-prio-${t.priority.toLowerCase()}`}>{t.priority}</span>
                    <span className={`badge badge-status-${t.status.replace(' ', '-').toLowerCase()}`}>{t.status}</span>
                  </div>
                  <div className="recent-mobile-title">{t.title}</div>
                  <div className="recent-mobile-meta">
                    {t.requester} · {smartTime(t.updated_at)}
                  </div>
                </Link>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  )
}