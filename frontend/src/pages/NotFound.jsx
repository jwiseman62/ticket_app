import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import EmptyState from '../components/EmptyState.jsx'

/*
 * No route matched.
 *
 * This replaces a catch-all that redirected every unknown URL to the home
 * page. That was quiet in the worst way: a mistyped link, a stale
 * bookmark and a route somebody forgot to register all produced the same
 * thing — a trip to the home page that looks deliberate. A whole evening
 * went into "the Contact sales button takes me home", which was not a
 * redirect bug at all; /contact-sales simply had no route yet, and the
 * fallback swallowed it.
 *
 * So this says what happened and shows the path it tried. If the path on
 * screen is one you expected to work, the route is missing. If it is
 * mangled, the link is wrong. Either way you know which of the two it is
 * without opening the router.
 *
 * Deliberately not a redirect: replacing the URL would destroy the one
 * piece of evidence worth having.
 */
export default function NotFound() {
  const { pathname } = useLocation()
  const { user } = useAuth()

  return (
    <div className="auth-page">
      <div className="auth-card">
        <EmptyState
          icon="🧭"
          title="That page doesn't exist"
          body="The address below didn't match anything in Tech Help. It may have been mistyped, or the page may have moved."
          action={
            <div className="notfound-actions">
              {/* The path is the diagnostic, so it gets the mono face the
                  rest of the app reserves for machine-issued strings. */}
              <code className="notfound-path">{pathname}</code>

              <div className="notfound-links">
                {user ? (
                  <>
                    <Link to="/dashboard" className="btn btn-primary">
                      Go to dashboard
                    </Link>
                    <Link to="/tickets" className="btn btn-secondary">
                      Open the queue
                    </Link>
                  </>
                ) : (
                  <>
                    <Link to="/" className="btn btn-primary">
                      Back to home
                    </Link>
                    <Link to="/login" className="btn btn-secondary">
                      Sign in
                    </Link>
                  </>
                )}
              </div>
            </div>
          }
        />
      </div>
    </div>
  )
}