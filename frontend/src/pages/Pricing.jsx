import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { useToast } from '../context/ToastContext.jsx'
import * as api from '../api.js'

/*
 * The pricing page. Public — someone comparing plans hasn't signed up yet.
 *
 * The plans themselves come from the server rather than being written here,
 * so the page and the stored plan ids cannot drift apart.
 *
 * Nothing on any tier is actually enforced anywhere in the application, and
 * the note at the bottom of this page says so in as many words. A demo that
 * quietly implies paywalls it doesn't have is a demo that misleads whoever
 * is evaluating it.
 */

export default function Pricing() {
  const { user } = useAuth()
  const toast    = useToast()

  const [plans,   setPlans]   = useState([])
  const [current, setCurrent] = useState('')
  const [canChange, setCanChange] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy,    setBusy]    = useState('')

  useEffect(() => {
    let cancelled = false
    api.listPlans()
      .then((rows) => { if (!cancelled) setPlans(rows) })
      .catch((err) => { if (!cancelled) toast.error(err.message) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [toast])

  // Only signed-in accounts have a plan to highlight.
  useEffect(() => {
    if (!user) return undefined
    let cancelled = false
    api.getMyPlan()
      .then((r) => {
        if (cancelled) return
        setCurrent(r.plan)
        setCanChange(r.can_change === true)
      })
      .catch(() => {})
    return () => { cancelled = true }
  }, [user])

  async function choose(planId) {
    if (!user) { toast.error('Sign in to change your plan.'); return }
    if (!canChange) {
      toast.error('Only an administrator can change your company\'s plan.')
      return
    }
    if (planId === current) return
    setBusy(planId)
    try {
      const r = await api.setMyPlan(planId)
      setCurrent(r.plan)
      toast.success(`You're on ${plans.find((p) => p.id === r.plan)?.name || r.plan}.`)
    } catch (err) {
      toast.error(err.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="pricing-page">
      <div className="pricing-inner">
        <header className="pricing-head">
          <h1>Plans that scale with the queue</h1>
          <p className="pricing-lede">
            Start free, move up when your desk outgrows it. Every plan
            includes unlimited tickets — we don't think charging per ticket
            makes anyone's support better.
          </p>
        </header>

        {loading ? (
          <p className="pricing-empty">Loading plans…</p>
        ) : (
          <div className="plan-grid">
            {plans.map((plan) => {
              const isCurrent = user && plan.id === current
              return (
                <section key={plan.id}
                         className={`plan-card${plan.highlight ? ' plan-card-featured' : ''}`}>
                  {plan.highlight && (
                    <span className="plan-ribbon">Most popular</span>
                  )}

                  <h2 className="plan-name">{plan.name}</h2>
                  <p className="plan-tagline">{plan.tagline}</p>

                  <p className="plan-price">
                    <strong>{plan.price}</strong>
                    <span className="plan-price-note">{plan.price_note}</span>
                  </p>

                  <ul className="plan-features">
                    {plan.features.map((f) => (
                      <li key={f.text}
                          className={f.included ? 'plan-yes' : 'plan-no'}>
                        <span aria-hidden="true">{f.included ? '✓' : '—'}</span>
                        <span>{f.text}</span>
                      </li>
                    ))}
                  </ul>

                  {isCurrent ? (
                    <button type="button" className="btn btn-secondary btn-block"
                            disabled>
                      Current plan
                    </button>
                  ) : plan.id === 'enterprise' ? (
                    <a className="btn btn-ghost btn-block"
                       href="https://www.linkedin.com/in/jefferson-wiseman-718332155"
                       target="_blank" rel="noopener noreferrer">
                      {plan.cta}
                    </a>
                  ) : (
                    <button type="button"
                            className={`btn btn-block ${plan.highlight
                              ? 'btn-primary' : 'btn-secondary'}`}
                            disabled={busy === plan.id || (user && !canChange)}
                            onClick={() => choose(plan.id)}>
                      {busy === plan.id ? 'Saving…'
                        : !user ? 'Get started'
                        : !canChange ? 'Admin only'
                        : (plan.id === 'starter' ? 'Downgrade' : 'Upgrade')}
                    </button>
                  )}
                </section>
              )
            })}
          </div>
        )}

        {!user && (
          <p className="pricing-signin">
            <Link to="/register">Create an account</Link> or{' '}
            <Link to="/login">sign in</Link> to pick a plan.
          </p>
        )}

        <div className="pricing-note">
          <strong>About these plans.</strong> Tech Help is a portfolio
          demonstration, and the tiers above are illustrative. The plan
          belongs to your company rather than to you, so only an
          administrator can change it. Choosing one records it against the
          company and nothing more —{' '}
          <strong>no feature is restricted on any plan</strong>, no payment is
          taken, and the limits listed are not enforced anywhere in the
          application. Everything shown as unavailable on Starter is, in fact,
          available to everyone.
        </div>

        <section className="pricing-faq">
          <h2>Questions people actually ask</h2>

          <h3>Can I change plans later?</h3>
          <p>
            Yes, in either direction and at any time, from this page or from
            your profile. In this demonstration it takes effect immediately
            because there is nothing to prorate.
          </p>

          <h3>Who can change our plan?</h3>
          <p>
            Any administrator at your company. The subscription belongs to
            the company, not to an individual, so one person cannot downgrade
            everybody else.
          </p>

          <h3>What counts as a technician?</h3>
          <p>
            Any account with the Technician or Admin role. Users — the people
            filing tickets — are never counted and never charged for, on any
            plan.
          </p>

          <h3>What happens to my data if I downgrade?</h3>
          <p>
            Nothing is deleted on a plan change. In a real deployment lower
            tiers would lose access to some features rather than the data
            behind them.
          </p>
        </section>
      </div>
    </div>
  )
}