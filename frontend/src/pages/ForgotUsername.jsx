import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import * as api from '../api.js'

/**
 * Look up which accounts belong to an email address.
 *
 * The answer is never shown on this page. It goes to the mailbox and
 * only to the mailbox — that is what makes it safe for this one lookup
 * to read across every company, which it has to, because not knowing
 * the company is the thing being asked about.
 *
 * So the screen after submitting says the same thing whether or not
 * anything was found. That is not evasiveness; a page that said "no
 * accounts for that address" would be a way to test whether a colleague
 * has an account, one address at a time.
 */
export default function ForgotUsername() {
  const [emailAvailable, setEmailAvailable] = useState(null)
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    api.recoveryOptions()
      .then((r) => setEmailAvailable(r.email === true))
      .catch(() => setEmailAvailable(false))
  }, [])

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      await api.forgotUsername(email.trim())
      setSent(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <Link to="/" className="auth-brand">Tech Help</Link>
        <h1 className="auth-title">Find your username</h1>

        {emailAvailable === false ? (
          <>
            <p className="auth-subtitle">Not available here</p>
            <div className="alert alert-warn">
              This deployment has no email provider configured, so nothing
              can be sent. An administrator at your company can tell you
              your username.
            </div>
            <p className="auth-footer">
              <Link to="/login">Back to sign in</Link>
            </p>
          </>
        ) : sent ? (
          <>
            <p className="auth-subtitle">Check your email</p>
            <div className="alert alert-success">
              If we have an account for that address, the username and the
              company it belongs to are on their way.
            </div>
            <p className="field-hint">
              Both are needed to sign in — the username on its own is not
              enough, because two companies can each have one of the same
              name.
            </p>
            <p className="auth-footer">
              <Link to="/login">Back to sign in</Link>
              &nbsp;·&nbsp;
              <Link to="/forgot-password">Reset a password</Link>
            </p>
          </>
        ) : (
          <>
            <p className="auth-subtitle">
              Tell us your email address and we will send you the accounts
              registered to it.
            </p>

            <form className="auth-form" onSubmit={submit}>
              <div className="form-group">
                <label htmlFor="email">Email address</label>
                <input
                  id="email" type="email" value={email}
                  autoComplete="email" autoFocus
                  onChange={(e) => setEmail(e.target.value)} required
                />
              </div>

              {error && <div className="alert alert-error">{error}</div>}

              <button className="btn btn-primary btn-block"
                      type="submit" disabled={busy || !email.includes('@')}>
                {busy ? 'Sending…' : 'Send my details'}
              </button>
            </form>

            <p className="auth-footer">
              <Link to="/login">Back to sign in</Link>
              &nbsp;·&nbsp;
              <Link to="/forgot-password">Forgotten your password?</Link>
            </p>
          </>
        )}
      </div>
    </div>
  )
}