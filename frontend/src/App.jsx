import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { AuthProvider, useAuth } from './context/AuthContext.jsx'
import { ThemeProvider } from './context/ThemeContext.jsx'
import { ToastProvider } from './context/ToastContext.jsx'
import { ConfirmProvider } from './context/ConfirmContext.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import RouteEffects from './components/RouteEffects.jsx'
import Navbar    from './components/Navbar.jsx'
import ChatWidget from './components/ChatWidget.jsx'
import TermsGate  from './components/TermsGate.jsx'
import Landing   from './pages/Landing.jsx'
import Terms     from './pages/Terms.jsx'
import Pricing   from './pages/Pricing.jsx'
import ContactSales from './pages/ContactSales.jsx'
import NotFound from './pages/NotFound.jsx'
import Welcome   from './pages/Welcome.jsx'
import Login     from './pages/Login.jsx'
import Register  from './pages/Register.jsx'
import Home      from './pages/Home.jsx'
import Queue     from './pages/Queue.jsx'
import Announcements from './pages/Announcements.jsx'
import Archive       from './pages/Archive.jsx'
import KnowledgeBase from './pages/KnowledgeBase.jsx'
import NewTicket     from './pages/NewTicket.jsx'
import Profile       from './pages/Profile.jsx'
import Redeem        from './pages/Redeem.jsx'
import Admin         from './pages/Admin.jsx'
import PlatformConsole from './pages/PlatformConsole.jsx'
import ForgotPassword  from './pages/ForgotPassword.jsx'
import ForgotUsername  from './pages/ForgotUsername.jsx'

// Public pages — always accessible, Navbar shown
function PublicLayout({ children }) {
  return (
    <div className="app-shell">
      <Navbar />
      <div className="page-content">{children}</div>
    </div>
  )
}

// Auth pages (login/register) — redirect away if already logged in.
//
// This is the ONLY place that decides where a signed-in person lands. The
// login handler used to navigate as well, and lost the race: the moment
// login() set the user, this component re-rendered and redirected first, so
// first-time accounts went to the dashboard and never saw the tour.
function AuthLayout({ children }) {
  const { user } = useAuth()
  if (!user) return children
  const landing = user.onboarded === false ? '/welcome' : '/dashboard'
  return <Navigate to={landing} replace />
}

// Private pages — redirect to login if not authenticated
function PrivateLayout({ children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  return (
    <div className="app-shell">
      <Navbar />
      <div className="page-content">{children}</div>
    </div>
  )
}

// Admin-only pages — non-admins go home rather than hit a dead end
function AdminLayout({ children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  if (user.role !== 'Both') return <Navigate to="/" replace />
  return (
    <div className="app-shell">
      <Navbar />
      <div className="page-content">{children}</div>
    </div>
  )
}

/**
 * The vendor's console. Not AdminLayout with an extra condition: being a
 * company admin and running the platform are different things, and
 * collapsing them into one wrapper is how an admin of some customer
 * eventually ends up one boolean away from everyone's data.
 *
 * A non-owner is sent to NotFound rather than redirected home, matching
 * what the API does — the route answers the same way whether or not it
 * exists for you.
 */
function PlatformLayout({ children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  if (!user.platformOwner) {
    return (
      <div className="app-shell">
        <Navbar />
        <div className="page-content"><NotFound /></div>
      </div>
    )
  }
  return (
    <div className="app-shell">
      <Navbar />
      <div className="page-content">{children}</div>
    </div>
  )
}

/**
 * Rendered once, beside the router rather than inside it.
 *
 * Every private route constructs its own <PrivateLayout>, so anything living
 * in that layout is unmounted and remounted on each navigation — which reset
 * the chat panel to collapsed and dropped the open thread. Out here it
 * survives route changes, which is the whole point of a persistent
 * messenger. It renders nothing when signed out.
 */
function GlobalChat() {
  const { user } = useAuth()
  return user ? <ChatWidget /> : null
}

/**
 * Stands between a signed-in account and the application.
 *
 * When the terms have changed, nothing else renders — not the routes, not
 * the chat widget — so there is no corner of the app reachable without
 * accepting first. Signed-out visitors are unaffected: they get the normal
 * routes, including the public /terms page.
 */
function Session() {
  const { user, termsRequired } = useAuth()

  if (user && termsRequired) return <TermsGate />

  return (
    <>
      <AppRoutes />
      {/* Sibling of the routes, so navigating doesn't remount it. */}
      <GlobalChat />
    </>
  )
}

function AppRoutes() {
  return (
    <Routes>
      {/* Public */}
      <Route path="/"          element={<PublicLayout><Landing /></PublicLayout>} />
      {/* Public on purpose: terms have to be readable before you sign up. */}
      <Route path="/terms"     element={<PublicLayout><Terms /></PublicLayout>} />
      {/* Public: people compare plans before they sign up. */}
      <Route path="/pricing"   element={<PublicLayout><Pricing /></PublicLayout>} />
      {/* Public: a prospective customer has no account yet. */}
      <Route path="/contact-sales" element={<PublicLayout><ContactSales /></PublicLayout>} />

      {/* Auth */}
      <Route path="/login"     element={<AuthLayout><Login /></AuthLayout>} />
      <Route path="/register"  element={<AuthLayout><Register /></AuthLayout>} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/forgot-username" element={<ForgotUsername />} />

      {/* Private */}
      {/* Not a gate: reachable, skippable, and replayable from the profile. */}
      <Route path="/welcome"   element={<PrivateLayout><Welcome /></PrivateLayout>} />
      <Route path="/dashboard" element={<PrivateLayout><Home /></PrivateLayout>} />
      <Route path="/tickets"   element={<PrivateLayout><Queue /></PrivateLayout>} />
      <Route path="/tickets/:id" element={<PrivateLayout><Queue /></PrivateLayout>} />
      <Route path="/announcements" element={<PrivateLayout><Announcements /></PrivateLayout>} />
      <Route path="/archive"   element={<PrivateLayout><Archive /></PrivateLayout>} />
      <Route path="/kb"        element={<PrivateLayout><KnowledgeBase /></PrivateLayout>} />
      <Route path="/new"       element={<PrivateLayout><NewTicket /></PrivateLayout>} />
      <Route path="/profile"   element={<PrivateLayout><Profile /></PrivateLayout>} />
      {/* Public: a scanned QR must work even when signed out, so the page
          itself handles the "please sign in first" case. */}
      <Route path="/redeem"    element={<Redeem />} />
      <Route path="/admin"     element={<AdminLayout><Admin /></AdminLayout>} />
      <Route path="/platform"  element={<PlatformLayout><PlatformConsole /></PlatformLayout>} />

      {/* No route matched.

          This used to be <Navigate to="/" replace />, which turned every
          unknown URL into a silent trip to the home page — a mistyped
          link, a stale bookmark and an unregistered route all looked
          identical, and all looked intentional. NotFound says what
          happened and shows the path, so a missing route announces
          itself instead of hiding as a redirect. */}
      <Route path="*" element={<PublicLayout><NotFound /></PublicLayout>} />
    </Routes>
  )
}

export default function App() {
  return (
    <ThemeProvider>
      <ToastProvider>
        <ConfirmProvider>
          <AuthProvider>
            <BrowserRouter>
              {/* Inside the router because it reads the location; outside
                  the boundary because it renders nothing to break. */}
              <RouteEffects />
              <ErrorBoundary>
                <Session />
              </ErrorBoundary>
            </BrowserRouter>
          </AuthProvider>
        </ConfirmProvider>
      </ToastProvider>
    </ThemeProvider>
  )
}