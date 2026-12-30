import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import * as api from '../api.js'
import { plural } from '../utils/text.js'
import UserManagement from '../components/UserManagement.jsx'
import InviteManager  from '../components/InviteManager.jsx'
import SalesInbox     from '../components/SalesInbox.jsx'

const TABS = [
  { id: 'users',   label: 'Users',        icon: '👥' },
  { id: 'invites', label: 'Access Codes', icon: '🎟' },
  /* Only rendered for an administrator of the founding organisation — the
     server decides, and says so in /sales-enquiries/count. See SalesInbox. */
  { id: 'sales',   label: 'Enterprise',   icon: '📨', platformOnly: true },
]

export default function Admin() {
  const { user } = useAuth()
  const [tab, setTab] = useState('users')
  const [sales, setSales] = useState({ allowed: false, outstanding: 0 })

  useEffect(() => {
    let cancelled = false
    api.salesEnquiryCount()
      .then((r) => { if (!cancelled) setSales(r) })
      // A customer admin gets allowed:false rather than an error, so a
      // failure here means the server is unreachable, not forbidden —
      // either way the tab stays hidden and nothing else is affected.
      .catch(() => {})
    return () => { cancelled = true }
  }, [])

  // Small headline counts so the page says something at a glance
  const [counts, setCounts] = useState(null)

  useEffect(() => {
    Promise.all([api.listUsers(), api.listPendingRequests()])
      .then(([users, pending]) => setCounts({
        users:   users.length,
        techs:   users.filter((u) => u.role === 'Technician').length,
        admins:  users.filter((u) => u.role === 'Both').length,
        pending: pending.length,
      }))
      .catch(() => setCounts(null))
  }, [])

  return (
    <div className="admin-page">
      <div className="admin-header">
        <div>
          <h1 className="home-title">Administration</h1>
          <p className="home-subtitle">
            Manage accounts, roles, and technician access codes.
          </p>
        </div>
        <Link to="/tickets" className="btn btn-secondary">← Back to tickets</Link>
      </div>

      {counts && (
        <div className="admin-counts">
          <div className="admin-count">
            <span className="admin-count-value">{counts.users}</span>
            <span className="admin-count-label">
              {plural(counts.users, 'Account')}
            </span>
          </div>
          <div className="admin-count">
            <span className="admin-count-value">{counts.techs}</span>
            <span className="admin-count-label">
              {plural(counts.techs, 'Technician')}
            </span>
          </div>
          <div className="admin-count">
            <span className="admin-count-value">{counts.admins}</span>
            <span className="admin-count-label">
              {plural(counts.admins, 'Admin')}
            </span>
          </div>
          <div className={`admin-count ${counts.pending > 0 ? 'admin-count-alert' : ''}`}>
            <span className="admin-count-value">{counts.pending}</span>
            <span className="admin-count-label">
              {plural(counts.pending, 'Pending request')}
            </span>
          </div>
        </div>
      )}

      <div className="tab-bar">
        {TABS.filter((t) => !t.platformOnly || sales.allowed).map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.icon} {t.label}
            {t.id === 'invites' && counts?.pending > 0 && (
              <span className="tab-badge">{counts.pending}</span>
            )}
            {t.id === 'sales' && sales.outstanding > 0 && (
              <span className="tab-badge">{sales.outstanding}</span>
            )}
          </button>
        ))}
      </div>

      {tab === 'users'   && <UserManagement currentUser={user} />}
      {tab === 'invites' && <InviteManager />}
      {tab === 'sales'   && sales.allowed && <SalesInbox />}
    </div>
  )
}