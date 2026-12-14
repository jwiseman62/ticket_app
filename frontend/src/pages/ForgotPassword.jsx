import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import * as api from '../api.js'
import { DEMO_MODE, DEMO_COMPANIES } from '../api.js'

/**
 * Reset a forgotten password with a code sent by email.
 *
 * Two steps on one page rather than two routes, because the second step
 * needs the company and username from the first and a refresh between
 * them would lose both. The code is entered on the same screen that
 * asked for it, which also makes it obvious which address to go and
 * look in.
 *
 * The company field is not optional and is not a convenience. Usernames
 * are unique within a company, so there is no such person as "jsmith"
 * until you say whose jsmith.
 */
export default function ForgotPassword() {
  const navigate = useNavigate()

  const [emailAvailable, setEmailAvailable] = useState(null)   // null = asking
  const [step, setStep] = useState('request')                  // request | code

  const [company, setCompany] = useState(DEMO_MODE ? DEMO_COMPANIES[0].name : '')
  const [username, setUsername] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')

  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    // Asked once, so the page can say what it can actually do before
    // taking anyone's details. A form that accepts an address and then
    // does nothing is worse than an honest refusal.
    api.recoveryOptions()
      .then((r) => setEmailAvailable(r.email === true))
      .catch(() => setEmailAvailable(false))
  }, [])

  async function requestCode(e) {
    e.preventDefault()
    if (!company.trim() || !username.trim()) return
    setBusy(true); setError('')
    try {
      const r = await api.forgotPassword(company.trim(), username.trim())
      setNotice(r.message)
      setStep('code')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function submitNewPassword(e) {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      await api.resetPassword(company.trim(), username.trim(),
                              code.trim(), password)
      navigate('/login', {
        state: { message: 'Password changed. Sign in with your new one.' },
      })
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
        <h1 className="auth-title">Reset your password</h1>

        {emailAvailable === false ? (
          <>
            <p className="auth-subtitle">Not available here</p>
            <div className="alert alert-warn">
              This deployment has no email provider configured, so a code
              cannot be sent. An administrator at your company can set a
              new password for you from the admin page.
            </div>
            <p className="auth-footer">
              <Link to="/login">Back to sign in</Link>
            </p>
          </>
        ) : step === 'request' ? (
          <>
            <p className="auth-subtitle">
              We will email you a six-digit code.
            </p>

            <form className="auth-form" onSubmit={requestCode}>
              <div className="form-group">
                <label htmlFor="company">Company</label>
                <input
                  id="company" value={company} autoComplete="organization"
                  onChange={(e) => setCompany(e.target.value)}
                  placeholder="The company you sign in to" required
                />
                <small className="field-hint">
                  Usernames belong to a company, so we need both.
                </small>
              </div>

              <div className="form-group">
                <label htmlFor="username">Username</label>
                <input
                  id="username" value={username} autoComplete="username"
                  onChange={(e) => setUsername(e.target.value)} required
                />
              </div>

              {error && <div className="alert alert-error">{error}</div>}

              <button className="btn btn-primary btn-block"
                      type="submit" disabled={busy}>
                {busy ? 'Sending…' : 'Send me a code'}
              </button>
            </form>

            <p className="auth-footer">
              Forgotten your username too?{' '}
              <Link to="/forgot-username">Look it up</Link>
              &nbsp;·&nbsp;
              <Link to="/login">Back to sign in</Link>
            </p>
          </>
        ) : (
          <>
            <p className="auth-subtitle">Enter the code</p>
            {notice && <div className="alert alert-success">{notice}</div>}

            <form className="auth-form" onSubmit={submitNewPassword}>
              <div className="form-group">
                <label htmlFor="code">Six-digit code</label>
                <input
                  id="code" className="verify-code-input" value={code}
                  inputMode="numeric" autoComplete="one-time-code"
                  maxLength={6} autoFocus
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="newpw">New password</label>
                <input
                  id="newpw" type="password" value={password}
                  autoComplete="new-password" minLength={8}
                  onChange={(e) => setPassword(e.target.value)} required
                />
                <small className="field-hint">At least 8 characters.</small>
              </div>

              {error && <div className="alert alert-error">{error}</div>}

              <button
                className="btn btn-primary btn-block" type="submit"
                disabled={busy || code.length !== 6 || password.length < 8}
              >
                {busy ? 'Changing…' : 'Change my password'}
              </button>
            </form>

            <p className="auth-footer">
              Didn&apos;t arrive?{' '}
              <button type="button" className="link-button"
                      onClick={() => { setStep('request'); setCode('') }}>
                Send another
              </button>
              &nbsp;·&nbsp;
              <Link to="/login">Back to sign in</Link>
            </p>
          </>
        )}
      </div>
    </div>
  )
}