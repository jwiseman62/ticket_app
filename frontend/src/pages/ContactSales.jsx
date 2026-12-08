import { useState } from 'react'
import { Link } from 'react-router-dom'
import * as api from '../api.js'

/*
 * The Enterprise enquiry form.
 *
 * Public, and its own route rather than a modal, for the same reason the
 * ticket detail got its own route: it can be linked to, it survives a
 * refresh, and somebody halfway through a long form does not lose it to a
 * stray click outside a dialog.
 *
 * Every field is required. That is a decision about what the form is for —
 * an enterprise enquiry that does not say how many seats or when is not
 * something anyone can act on, and the reply would only be a request for
 * the same information. The cost is a longer form and some people leaving,
 * which for a qualified-lead form is the trade you want.
 *
 * The server validates all of this again. Everything here is to save a
 * round trip, not to be trusted.
 */

const COMPANY_SIZES = ['1-50', '51-200', '201-1000', '1001-5000', '5000+']

const TIMELINES = [
  'Immediately',
  'This quarter',
  'Next quarter',
  '6-12 months',
  'Researching',
]

const TOOLS = [
  'Nothing formal',
  'Shared inbox',
  'Spreadsheets',
  'Jira Service Management',
  'Zendesk',
  'ServiceNow',
  'Freshservice',
  'Other',
]

const EMPTY = {
  full_name: '', work_email: '', job_title: '', company: '',
  company_size: '', seats: '', current_tool: '', timeline: '',
  country: '', message: '',
  website: '',           // honeypot — see below
}

export default function ContactSales() {
  const [form, setForm] = useState(EMPTY)
  const [errors, setErrors] = useState({})
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState(false)
  const [failed, setFailed] = useState('')

  const set = (field) => (e) => {
    setForm((f) => ({ ...f, [field]: e.target.value }))
    // Clear this field's error as soon as it is touched. Leaving it up
    // while someone fixes it is nagging, not helping.
    setErrors((prev) => (prev[field] ? { ...prev, [field]: '' } : prev))
  }

  /** Mirrors the server's rules so the common mistakes never leave here. */
  function validate() {
    const next = {}
    const text = (v) => String(v || '').trim()

    if (text(form.full_name).length < 2) next.full_name = 'Please give your name.'
    if (text(form.job_title).length < 2) next.job_title = 'Please give your job title.'
    if (text(form.company).length < 2) next.company = 'Please give your company name.'
    if (text(form.country).length < 2) next.country = 'Please give your country.'

    const email = text(form.work_email).toLowerCase()
    if (!email.includes('@') || !email.split('@').pop().includes('.')) {
      next.work_email = 'That does not look like an email address.'
    }

    if (!COMPANY_SIZES.includes(form.company_size)) next.company_size = 'Choose a size.'
    if (!TIMELINES.includes(form.timeline)) next.timeline = 'Choose a timeline.'
    if (!TOOLS.includes(form.current_tool)) next.current_tool = 'Choose one.'

    const seats = Number(form.seats)
    if (!Number.isInteger(seats) || seats < 1) {
      next.seats = 'How many technicians need an account?'
    }

    if (text(form.message).length < 10) {
      next.message = 'Please say a little about what you need.'
    }

    setErrors(next)
    return Object.keys(next).length === 0
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setFailed('')
    if (!validate()) {
      // Put the cursor on the first thing that needs fixing rather than
      // leaving someone to hunt for the red text.
      document.querySelector('[aria-invalid="true"]')?.focus()
      return
    }

    setSending(true)
    try {
      await api.submitSalesEnquiry({ ...form, seats: Number(form.seats) })
      setSent(true)
    } catch (err) {
      setFailed(err.message || 'Something went wrong. Please try again.')
    } finally {
      setSending(false)
    }
  }

  if (sent) {
    return (
      <div className="sales-page">
        <div className="sales-card sales-done">
          <span className="sales-done-mark" aria-hidden="true">✓</span>
          <h1>Thanks — that's with us</h1>
          <p>
            Someone will reply to <strong>{form.work_email}</strong>, usually
            within one working day.
          </p>
          <p className="sales-note">
            This is a portfolio demonstration, so there is no sales team and
            nothing is sold. Your enquiry is stored in the demo database and
            deleted when it resets overnight.
          </p>
          <div className="sales-done-actions">
            <Link to="/pricing" className="btn btn-secondary">Back to pricing</Link>
            <Link to="/register" className="btn btn-primary">Try it free instead</Link>
          </div>
        </div>
      </div>
    )
  }

  const field = (name) => ({
    id: name,
    value: form[name],
    onChange: set(name),
    'aria-invalid': errors[name] ? 'true' : undefined,
    'aria-describedby': errors[name] ? `${name}-error` : undefined,
  })

  const Error = ({ name }) =>
    errors[name] ? (
      <p className="sales-error" id={`${name}-error`}>{errors[name]}</p>
    ) : null

  return (
    <div className="sales-page">
      <div className="sales-card">
        <header className="sales-head">
          <p className="sales-eyebrow">Enterprise</p>
          <h1>Talk to us about a rollout</h1>
          <p className="sales-lede">
            Tell us how your help desk runs today and we'll come back with
            what Enterprise would look like for your team — pricing, single
            sign-on, data residency and migration.
          </p>
        </header>

        <div className="alert alert-info-soft sales-demo-note">
          This is a portfolio project, not a company. Nothing is sold here and
          no one is contacted. What you enter is stored in the demo database,
          visible to the demo's administrator, and wiped when it resets
          overnight — so please don't put anything confidential in it.
        </div>

        <form onSubmit={handleSubmit} className="sales-form" noValidate>
          {failed && <div className="alert alert-error">{failed}</div>}

          {/* Honeypot.
              Positioned off-screen rather than display:none — some bots
              skip hidden inputs but fill anything they can parse. A person
              never reaches it: it is out of the tab order and hidden from
              screen readers. Anything in it and the server drops the
              submission without saying so. */}
          <div className="sales-hp" aria-hidden="true">
            <label htmlFor="website">Leave this empty</label>
            <input
              id="website" name="website" type="text" tabIndex={-1}
              autoComplete="off"
              value={form.website} onChange={set('website')}
            />
          </div>

          <fieldset className="sales-fieldset">
            <legend>About you</legend>
            <div className="sales-grid">
              <div className="form-group">
                <label htmlFor="full_name">Full name</label>
                <input type="text" autoComplete="name" {...field('full_name')} />
                <Error name="full_name" />
              </div>
              <div className="form-group">
                <label htmlFor="job_title">Job title</label>
                <input type="text" autoComplete="organization-title" {...field('job_title')} />
                <Error name="job_title" />
              </div>
              <div className="form-group">
                <label htmlFor="work_email">Work email</label>
                <input type="email" autoComplete="email" {...field('work_email')} />
                <Error name="work_email" />
              </div>
              <div className="form-group">
                <label htmlFor="country">Country</label>
                <input type="text" autoComplete="country-name" {...field('country')} />
                <Error name="country" />
              </div>
            </div>
          </fieldset>

          <fieldset className="sales-fieldset">
            <legend>About your company</legend>
            <div className="sales-grid">
              <div className="form-group">
                <label htmlFor="company">Company</label>
                <input type="text" autoComplete="organization" {...field('company')} />
                <Error name="company" />
              </div>
              <div className="form-group">
                <label htmlFor="company_size">Employees</label>
                <select {...field('company_size')}>
                  <option value="">Choose…</option>
                  {COMPANY_SIZES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <Error name="company_size" />
              </div>
              <div className="form-group">
                <label htmlFor="seats">Technicians needing an account</label>
                <input type="number" min="1" step="1" inputMode="numeric" {...field('seats')} />
                <Error name="seats" />
              </div>
              <div className="form-group">
                <label htmlFor="current_tool">What you use today</label>
                <select {...field('current_tool')}>
                  <option value="">Choose…</option>
                  {TOOLS.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
                <Error name="current_tool" />
              </div>
            </div>
          </fieldset>

          <fieldset className="sales-fieldset">
            <legend>What you need</legend>
            <div className="form-group">
              <label htmlFor="timeline">When would you want to be live?</label>
              <select {...field('timeline')}>
                <option value="">Choose…</option>
                {TIMELINES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <Error name="timeline" />
            </div>
            <div className="form-group">
              <label htmlFor="message">
                What are you trying to solve?
              </label>
              <textarea rows={5} {...field('message')} />
              <Error name="message" />
            </div>
          </fieldset>

          <div className="sales-actions">
            <Link to="/pricing" className="btn btn-ghost">Back to pricing</Link>
            <button type="submit" className="btn btn-primary" disabled={sending}>
              {sending ? 'Sending…' : 'Send enquiry'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}