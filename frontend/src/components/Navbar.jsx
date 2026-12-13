import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { roleLabel } from '../utils/roles.js'
import { useTheme } from '../context/ThemeContext.jsx'

export default function Navbar() {
  const { user, logout }       = useAuth()
  const { theme, toggleTheme } = useTheme()
  const location               = useLocation()
  const [open, setOpen]        = useState(false)

  const privateLinks = [
    { to: '/',          label: 'Home' },
    { to: '/dashboard', label: 'Dashboard' },
    { to: '/tickets',   label: 'Tickets'   },
    { to: '/announcements', label: 'Announcements' },
    { to: '/archive',   label: 'Archive'   },
    { to: '/kb',        label: 'Knowledge Base' },
    // Admin tools live on their own page rather than cluttering the sidebar
    ...(user?.role === 'Both' ? [{ to: '/admin', label: 'Admin' }] : []),
  ]

  const isDark = theme === 'dark'

  return (
    <nav className="navbar">
      {/* Brand — always goes home */}
      <Link to="/" className="navbar-brand" onClick={() => setOpen(false)}>
        <span className="navbar-icon">🎫</span>
        <span className="navbar-title">Tech Help</span>
      </Link>

      {/* ── Logged-in nav ── */}
      {user && (
        <div className={`navbar-links ${open ? 'open' : ''}`}>
          {privateLinks.map(({ to, label }) => (
            <Link
              key={to}
              to={to}
              className={`nav-link ${location.pathname === to ? 'active' : ''}`}
              onClick={() => setOpen(false)}
            >
              {label}
            </Link>
          ))}

          {/* Your name in the bar is a link to the profile, and that name is
              hidden once the bar collapses — so without this entry the
              account page has no route at all below 1024px. It was the only
              link to /profile in the application.

              Here rather than in privateLinks because it belongs to the
              account, not to the product, and because the bar has no room
              for a seventh link above the breakpoint. */}
          <Link
            to="/profile"
            className={`nav-link nav-link-account ${location.pathname === '/profile' ? 'active' : ''}`}
            onClick={() => setOpen(false)}
          >
            {user.name} · Profile
          </Link>

          {/* Mirrors the ◆ control in the toolbar, which is hidden once the
              bar collapses. Owners only. */}
          {user.platformOwner && (
            <Link
              to="/platform"
              className={`nav-link nav-link-console ${location.pathname === '/platform' ? 'active' : ''}`}
              onClick={() => setOpen(false)}
            >
              ◆ Platform console
            </Link>
          )}

          {/* The "＋ Get help" button in the right-hand cluster is hidden
              once the bar collapses, so the action moves into the menu
              rather than disappearing. CSS shows exactly one of the two. */}
          <Link
            to="/new"
            className="nav-link nav-link-cta"
            onClick={() => setOpen(false)}
          >
            ＋ Get help
          </Link>
        </div>
      )}

      {/* ── Logged-out nav ── */}
      {!user && (
        <div className={`navbar-links ${open ? 'open' : ''}`}>
          <Link to="/login" className="nav-link" onClick={() => setOpen(false)}>
            Sign In
          </Link>
          <Link to="/register" className="btn btn-primary btn-sm" onClick={() => setOpen(false)}>
            Get Started
          </Link>
        </div>
      )}

      {/* ── Right-hand controls ── */}
      <div className="navbar-right">
        <button
          type="button"
          className="theme-toggle"
          onClick={toggleTheme}
          aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
          title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
        >
          {isDark ? '☀️' : '🌙'}
        </button>

        {/* The console gets a mark rather than a word. Seven nav links, a
            call to action and the account block already fill the bar at
            1280px; an eighth label does not fit at any width people
            actually use. Icon-only here, spelled out in the menu. */}
        {user?.platformOwner && (
          <Link
            to="/platform"
            className="navbar-console"
            title="Platform console"
            aria-label="Platform console"
          >
            ◆
          </Link>
        )}

        {user && (
          <>
            <Link to="/new" className="btn btn-primary btn-sm navbar-cta">
              ＋ Get help
            </Link>
            <div className="navbar-user">
              <Link to="/profile" className="navbar-username" title="Your profile">
                {user.name}
              </Link>
              {user.company && (
                <span className="navbar-company" title="Signed in to this company">
                  {user.company}
                </span>
              )}
              <span className="navbar-role-badge">{roleLabel(user.role)}</span>
              <button className="btn btn-ghost btn-sm" onClick={logout}>Sign Out</button>
            </div>
          </>
        )}

        {/* Hamburger — mobile only */}
        <button
          className="navbar-hamburger"
          onClick={() => setOpen((o) => !o)}
          aria-label="Toggle menu"
        >
          {open ? '✕' : '☰'}
        </button>
      </div>
    </nav>
  )
}