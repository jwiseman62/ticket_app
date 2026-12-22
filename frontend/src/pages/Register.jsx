import { useState, useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import * as api from '../api.js'

const MIN_PASSWORD = 8

export default function Register() {
  const navigate = useNavigate()
  const [form, setForm] = useState({
    company: '', name: '', email: '', password: '', confirm: '',
    accountType: 'Requester',
    // Which of the two signup paths this is. The server decides the truth
    // from whether the company already exists — this only decides what the
    // form shows, so claiming to be founding a company that already exists
    // gets you nothing but a different message at the end.
    setupKind: 'join',
    companyPlan: 'starter',
  })
  const [plans, setPlans] = useState([])
  const [error,   setError]   = useState('')
  const [loading, setLoading] = useState(false)
  const [agreed,  setAgreed]  = useState(false)

  const set = (field) => (e) => setForm((p) => ({ ...p, [field]: e.target.value }))

  // Only needed on the "new company" path, but fetched up front so the
  // tiers don't pop in after the radio is clicked.
  useEffect(() => {
    let cancelled = false
    api.listPlansPublic()
      .then((rows) => { if (!cancelled) setPlans(rows) })
      .catch(() => {})          // the form still works without them
    return () => { cancelled = true }
  }, [])

  const founding = form.setupKind === 'new'

  const pwTooShort = form.password.length > 0 && form.password.length < MIN_PASSWORD
  const mismatch   = form.confirm.length > 0 && form.password !== form.confirm
  const wantsTech  = form.accountType === 'Technician'

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')

    if (form.password.length < MIN_PASSWORD) {
      setError(`Password must be at least ${MIN_PASSWORD} characters.`)
      return
    }
    if (form.password !== form.confirm) {
      setError('Passwords do not match.')
      return
    }

    setLoading(true)
    try {
      const res = await api.register(
        form.company, form.name, form.email, form.password,
        wantsTech ? 'Technician' : '',
        founding ? form.companyPlan : 'starter',
      )
      // The server reports which path it actually took, which may not be
      // the one the form assumed.
      const planName = plans.find((p) => p.id === res.company_plan)?.name
                       || res.company_plan
      navigate('/login', {
        state: {
          message: res.awaiting_approval
            // Sending them to a sign-in that will refuse them would be a
            // worse experience than saying so here. The account exists
            // and the password is theirs; only the company is waiting.
            ? `${res.company} has been registered and is waiting to be `
              + `approved. We'll let ${res.email} know as soon as it is — `
              + `you won't be able to sign in until then.`
            : res.founded_company
            ? `${res.company} created on the ${planName} plan, and you're its `
              + `administrator. Sign in with your company name to get started.`
            : wantsTech
              ? `Account created at ${res.company}. Sign in to get started — an `
                + `administrator will send you an access code to unlock `
                + `Technician tools.`
              : `Account created at ${res.company}. Please sign in.`,
        },
      })
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <h1 className="auth-title">🎫 Tech Help</h1>
        <h2 className="auth-subtitle">Create Account</h2>

        <form onSubmit={handleSubmit} className="auth-form">
          {error && <div className="alert alert-error">{error}</div>}

          {/* Account type */}
          <div className="form-group">
            <label>I'm signing up as…</label>
            <div className="account-type-choice">
              <button
                type="button"
                className={`account-type ${!wantsTech ? 'selected' : ''}`}
                onClick={() => setForm((p) => ({ ...p, accountType: 'Requester' }))}
              >
                <span className="account-type-icon">🙋</span>
                <span className="account-type-label">User</span>
                <span className="account-type-blurb">I need help with something</span>
              </button>
              <button
                type="button"
                className={`account-type ${wantsTech ? 'selected' : ''}`}
                onClick={() => setForm((p) => ({ ...p, accountType: 'Technician' }))}
              >
                <span className="account-type-icon">🔧</span>
                <span className="account-type-label">Technician</span>
                <span className="account-type-blurb">I fix things — needs approval</span>
              </button>
            </div>
          </div>

          {wantsTech && (
            <div className="alert alert-info-soft">
              <strong>Technician accounts need approval.</strong> You'll be able
              to sign in right away and file tickets. An administrator will send
              you an access code — scan it or enter it to unlock technician
              tools.
            </div>
          )}

          <div className="form-group">
            <label htmlFor="company">Company</label>
            <input
              id="company" type="text" value={form.company} onChange={set('company')}
              required autoFocus autoComplete="organization"
              placeholder="Your company's name"
            />
            <span className="field-hint">
              {founding
                ? "You'll be set up as this company's administrator."
                : 'An administrator there can give you more access once '
                  + "you've signed up."}
            </span>
          </div>

          {/* Which path this is. The server decides the truth from whether
              the company exists — this only decides what the form shows.
              Asking rather than looking it up is deliberate: an endpoint
              that reported whether a company exists would let anyone
              enumerate every customer, which is exactly what the sign-in
              form refuses to do by returning the same error either way. */}
          <div className="form-group">
            <span className="setup-legend">Are you setting up a new company?</span>
            <div className="setup-choice">
              <label className={`setup-option${!founding ? ' is-active' : ''}`}>
                <input
                  type="radio" name="setupKind" value="join"
                  checked={!founding} onChange={set('setupKind')}
                />
                <span>
                  <strong>Joining my company</strong>
                  <em>It already uses Tech Help</em>
                </span>
              </label>
              <label className={`setup-option${founding ? ' is-active' : ''}`}>
                <input
                  type="radio" name="setupKind" value="new"
                  checked={founding} onChange={set('setupKind')}
                />
                <span>
                  <strong>Setting it up</strong>
                  <em>I'll be the administrator</em>
                </span>
              </label>
            </div>
          </div>

          {founding && (
            <div className="form-group">
              <span className="setup-legend">Choose a plan</span>
              <div className="signup-plans">
                {plans.map((plan) => (
                  <label
                    key={plan.id}
                    className={`signup-plan${form.companyPlan === plan.id ? ' is-active' : ''}`}
                  >
                    <input
                      type="radio" name="companyPlan" value={plan.id}
                      checked={form.companyPlan === plan.id}
                      onChange={set('companyPlan')}
                    />
                    <span className="signup-plan-body">
                      <strong>{plan.name}</strong>
                      <span className="signup-plan-price">
                        {plan.price}
                        <em> {plan.price_note}</em>
                      </span>
                      <span className="signup-plan-tagline">{plan.tagline}</span>
                    </span>
                  </label>
                ))}
              </div>
              <span className="field-hint">
                Changeable at any time from the pricing page, by any
                administrator at your company. Nothing is charged — see{' '}
                <Link to="/pricing" target="_blank" rel="noopener noreferrer">
                  the plans
                </Link>{' '}
                for what that means here.
              </span>
            </div>
          )}

          <div className="form-group">
            <label htmlFor="name">Username</label>
            <input
              id="name" type="text" value={form.name} onChange={set('name')}
              required autoComplete="username" minLength={2}
            />
            <span className="field-hint">
              Only needs to be unique within your company.
            </span>
          </div>

          <div className="form-group">
            <label htmlFor="email">Email</label>
            <input
              id="email" type="email" value={form.email} onChange={set('email')}
              required autoComplete="email"
            />
            <span className="field-hint">Ticket notifications are sent here.</span>
          </div>

          <div className="form-group">
            <label htmlFor="pw">Password</label>
            <input
              id="pw" type="password" value={form.password} onChange={set('password')}
              required autoComplete="new-password" minLength={MIN_PASSWORD}
              className={pwTooShort ? 'input-invalid' : ''}
            />
            <span className={`field-hint ${pwTooShort ? 'field-hint-warn' : ''}`}>
              At least {MIN_PASSWORD} characters.
            </span>
          </div>

          <div className="form-group">
            <label htmlFor="pw2">Confirm Password</label>
            <input
              id="pw2" type="password" value={form.confirm} onChange={set('confirm')}
              required autoComplete="new-password"
              className={mismatch ? 'input-invalid' : ''}
            />
            {mismatch && (
              <span className="field-hint field-hint-warn">Passwords do not match.</span>
            )}
          </div>

          <label className="form-consent">
            <input
              type="checkbox" required
              checked={agreed}
              onChange={(e) => setAgreed(e.target.checked)}
            />
            <span>
              I agree to the{' '}
              {/* Opens in a new tab so a half-filled form isn't lost. */}
              <Link to="/terms" target="_blank" rel="noopener noreferrer">
                Terms of Service
              </Link>
              , and I understand this is a demonstration project whose data is
              reset regularly.
            </span>
          </label>

          <button type="submit" className="btn btn-primary btn-block"
                  disabled={loading || !agreed}>
            {loading ? 'Creating…' : 'Create Account'}
          </button>
        </form>

        <p className="auth-footer">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      </div>
    </div>
  )
}