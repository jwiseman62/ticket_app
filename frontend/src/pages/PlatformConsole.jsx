import { useCallback, useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext.jsx'
import * as api from '../api.js'
import { plural } from '../utils/text.js'

/**
 * The vendor's console: every customer company at a glance.
 *
 * What this page deliberately cannot do is as much the point as what it
 * can. There is no way to read a customer's tickets from here, because
 * the server has no endpoint that would return one. The console answers
 * "how is this company doing" with counts and dates, and "what is in
 * their tickets" not at all.
 *
 * Reachable only by an account carrying platform_owner_since, which is
 * granted by `python manage.py owner grant <username>` and by nothing
 * else — no API, no registration path, nothing in the demo seed.
 */

const PLANS = ['starter', 'professional', 'enterprise']

/* Past tense, written out. Appending "d" to the action name turns
   company.suspend into "suspendd" and company.plan into "pland". */
const VERBS = {
  'company.suspend': 'suspended',
  'company.reactivate': 'reactivated',
  'company.plan': 'changed the plan for',
  'company.delete': 'deleted',
}

/** 2026-12-13T20:19:58+00:00 → 13 Dec 2026 */
function shortDate(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleDateString(undefined,
    { day: 'numeric', month: 'short', year: 'numeric' })
}

/** How long ago, in the roughest useful unit. */
function since(iso) {
  if (!iso) return 'never'
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return 'never'
  const days = Math.floor((Date.now() - then) / 86400000)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  if (days < 31) return `${days} days ago`
  const months = Math.round(days / 30)
  if (months < 24) return `${months} month${months === 1 ? '' : 's'} ago`
  return `${Math.round(days / 365)} years ago`
}

/**
 * Every write in this console needs a reason, because every write lands
 * in an audit record that someone may have to read a year later. One
 * dialog serves all of them rather than three near-identical ones.
 */
function ReasonDialog({ open, title, body, confirmLabel, danger,
                        requireText, blocked, optionalReason,
                        onCancel, onConfirm }) {
  const [reason, setReason] = useState('')
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (open) { setReason(''); setTyped(''); setError(''); setBusy(false) }
  }, [open])

  if (!open) return null

  // Approving needs no justification; refusing somebody does.
  const reasonOk = optionalReason || reason.trim().length >= 8
  const textOk = !requireText || typed.trim().toLowerCase() === requireText
  const ready = reasonOk && textOk && !busy && !blocked

  async function submit(e) {
    e.preventDefault()
    if (!ready) return
    setBusy(true); setError('')
    try {
      await onConfirm(reason.trim(), typed.trim())
    } catch (err) {
      setError(err?.message || 'That did not work.')
      setBusy(false)
    }
  }

  return (
    <div className="pl-scrim" role="dialog" aria-modal="true"
         aria-label={title}>
      <form className="pl-dialog" onSubmit={submit}>
        <h2>{title}</h2>
        {body && <p className="pl-dialog-body">{body}</p>}

        {requireText && (
          <label className="pl-field">
            <span>Type <code>{requireText}</code> to confirm</span>
            <input value={typed} onChange={(e) => setTyped(e.target.value)}
                   autoComplete="off" spellCheck="false" />
          </label>
        )}

        <label className="pl-field">
          <span>
            {optionalReason ? 'Note' : 'Reason'} — goes in the audit record
          </span>
          <textarea rows={3} value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="e.g. unpaid invoice, 90 days overdue" />
          <small className={reasonOk ? 'pl-hint' : 'pl-hint pl-hint-short'}>
            {optionalReason
              ? 'Optional.'
              : reasonOk ? 'Long enough.' : 'At least 8 characters.'}
          </small>
        </label>

        {error && <p className="pl-error" role="alert">{error}</p>}

        <div className="pl-dialog-actions">
          <button type="button" className="btn btn-ghost btn-sm"
                  onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button type="submit" disabled={!ready}
                  className={`btn btn-sm ${danger ? 'btn-danger' : 'btn-primary'}`}>
            {busy ? 'Working…' : confirmLabel}
          </button>
        </div>
      </form>
    </div>
  )
}

function Stat({ label, value, tone }) {
  return (
    <div className={`pl-stat${tone ? ` pl-stat-${tone}` : ''}`}>
      <span className="pl-stat-value">{value}</span>
      <span className="pl-stat-label">{label}</span>
    </div>
  )
}

/**
 * One company waiting to be let in.
 *
 * Shows the registration details and nothing else, because that is what
 * the decision rests on and there is nothing else to show — a pending
 * company has never been signed in to, so it has no tickets, no people
 * beyond its founder and no activity.
 */
function PendingCard({ company, onDecide }) {
  const c = company
  return (
    <article className="pl-company pl-pending">
      <header className="pl-company-head">
        <div>
          <h3>
            {c.name}
            <span className="pl-tag pl-tag-wait">waiting {since(c.pending_since)}</span>
          </h3>
          <p className="pl-company-meta">
            <code>{c.slug}</code> · asked for {c.plan} · registered{' '}
            {shortDate(c.created_at)}
          </p>
        </div>
        <div className="pl-company-actions">
          <button className="btn btn-ghost btn-sm pl-danger-link"
                  onClick={() => onDecide('reject', c)}>
            Decline
          </button>
          <button className="btn btn-primary btn-sm"
                  onClick={() => onDecide('approve', c)}>
            Approve
          </button>
        </div>
      </header>

      <dl className="pl-figures">
        <div><dt>Registered by</dt><dd>{c.founder || '—'}</dd></div>
        <div>
          <dt>Email</dt>
          <dd>
            {c.founder_email
              ? <a href={`mailto:${c.founder_email}`}>{c.founder_email}</a>
              : '—'}
          </dd>
        </div>
      </dl>
    </article>
  )
}


function CompanyRow({ company, isOwn, onAction }) {
  const c = company
  return (
    <article className={`pl-company${c.suspended_at ? ' is-suspended' : ''}`}>
      <header className="pl-company-head">
        <div>
          <h3>
            {c.name}
            {isOwn && <span className="pl-tag">your company</span>}
            {c.suspended_at && <span className="pl-tag pl-tag-off">suspended</span>}
            {c.pending_since && !c.rejected_at
              && <span className="pl-tag pl-tag-wait">awaiting approval</span>}
            {c.rejected_at && <span className="pl-tag pl-tag-off">declined</span>}
          </h3>
          <p className="pl-company-meta">
            <code>{c.slug}</code> · {c.plan} · joined {shortDate(c.created_at)}
          </p>
        </div>
        <div className="pl-company-actions">
          <button className="btn btn-ghost btn-sm"
                  onClick={() => onAction('plan', c)}>
            Change plan
          </button>
          {c.suspended_at ? (
            <button className="btn btn-secondary btn-sm"
                    onClick={() => onAction('reactivate', c)}>
              Reactivate
            </button>
          ) : (
            <button className="btn btn-ghost btn-sm" disabled={isOwn}
                    title={isOwn ? 'You cannot suspend your own company' : ''}
                    onClick={() => onAction('suspend', c)}>
              Suspend
            </button>
          )}
          <button className="btn btn-ghost btn-sm pl-danger-link" disabled={isOwn}
                  title={isOwn ? 'You cannot delete your own company' : ''}
                  onClick={() => onAction('delete', c)}>
            Delete
          </button>
        </div>
      </header>

      {c.suspended_at && (
        <p className="pl-suspend-note">
          Suspended {shortDate(c.suspended_at)} — {c.suspended_reason}
        </p>
      )}

      <dl className="pl-figures">
        <div><dt>People</dt><dd>{c.users_total}</dd></div>
        <div><dt>Admins</dt><dd>{c.admins}</dd></div>
        <div><dt>Technicians</dt><dd>{c.technicians}</dd></div>
        <div><dt>Requesters</dt><dd>{c.requesters}</dd></div>
        <div className="pl-figures-gap"><dt>Tickets</dt><dd>{c.tickets_total}</dd></div>
        <div><dt>Open</dt><dd>{c.tickets_open}</dd></div>
        <div><dt>In progress</dt><dd>{c.tickets_in_progress}</dd></div>
        <div><dt>Closed</dt><dd>{c.tickets_closed}</dd></div>
        <div className="pl-figures-gap"><dt>Last activity</dt>
          <dd title={c.last_activity || ''}>{since(c.last_activity)}</dd></div>
      </dl>
    </article>
  )
}

export default function PlatformConsole() {
  const { user } = useAuth()
  const [overview, setOverview] = useState(null)
  const [companies, setCompanies] = useState([])
  const [pending, setPending] = useState([])
  const [audit, setAudit] = useState([])
  // The queue leads, because it is the only part of this console that
  // somebody is waiting on. Everything else can be looked at whenever.
  const [tab, setTab] = useState('pending')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [dialog, setDialog] = useState(null)
  const [flash, setFlash] = useState('')

  const load = useCallback(async () => {
    setError('')
    try {
      const [o, c, p, a] = await Promise.all([
        api.platformOverview(), api.platformCompanies(),
        api.platformPending(), api.platformAudit(),
      ])
      setOverview(o); setCompanies(c); setPending(p); setAudit(a)
    } catch (err) {
      setError(err?.message || 'Could not load the console.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  function openAction(kind, company) {
    setDialog({ kind, company, plan: company.plan })
  }

  async function confirmAction(reason, typed) {
    const { kind, company, plan } = dialog
    if (kind === 'approve') await api.approveCompany(company.id, reason)
    if (kind === 'reject') await api.rejectCompany(company.id, reason)
    if (kind === 'suspend') await api.suspendCompany(company.id, reason)
    if (kind === 'reactivate') await api.reactivateCompany(company.id, reason)
    if (kind === 'plan') await api.changeCompanyPlan(company.id, plan, reason)
    if (kind === 'delete') await api.deleteCompany(company.id, typed, reason)
    setDialog(null)
    setFlash({
      approve: `${company.name} approved — they can sign in now.`,
      reject: `${company.name} declined.`,
      delete: `${company.name} deleted.`,
      plan: `${company.name} moved to ${plan}.`,
      suspend: `${company.name} suspended.`,
      reactivate: `${company.name} reactivated.`,
    }[kind] || 'Done.')
    await load()
  }

  if (loading) return <div className="pl-page"><p>Loading the console…</p></div>

  if (error) {
    return (
      <div className="pl-page">
        <h1 className="pl-title">Platform</h1>
        <p className="pl-error" role="alert">{error}</p>
        <button className="btn btn-ghost btn-sm" onClick={load}>Try again</button>
      </div>
    )
  }

  const d = dialog

  /* One dialog, four jobs. Spread into the shared props rather than
     indexed out of them: `{...}[d.kind]` returns the variant alone and
     silently drops `open` and the handlers around it, which renders
     nothing at all and looks like the button not working. */
  const variants = !d ? {} : {
    approve: {
      title: `Approve ${d.company.name}?`,
      body: `${d.company.founder || 'Whoever registered it'} will be able `
          + 'to sign in immediately and administer the company. A note is '
          + 'optional but goes on the record.',
      confirmLabel: 'Approve',
      optionalReason: true,
    },
    reject: {
      title: `Decline ${d.company.name}?`,
      body: 'Nobody in this company will be able to sign in. The reason is '
          + 'recorded for you and is never shown to them. You can approve '
          + 'it later if you change your mind.',
      confirmLabel: 'Decline registration',
      danger: true,
    },
    suspend: {
      title: `Suspend ${d.company.name}?`,
      body: 'Everyone in this company is signed out immediately and cannot '
          + 'sign in again until you reactivate it. Their data is untouched.',
      confirmLabel: 'Suspend company',
    },
    reactivate: {
      title: `Reactivate ${d.company.name}?`,
      body: 'Everyone in this company can sign in again straight away.',
      confirmLabel: 'Reactivate',
    },
    plan: {
      title: `Change ${d.company.name}'s plan`,
      confirmLabel: 'Change plan',
    },
    delete: {
      title: `Delete ${d.company.name}?`,
      body: 'Every ticket, comment, message, article and account belonging '
          + 'to this company is removed. This cannot be undone.',
      confirmLabel: 'Delete permanently',
      danger: true,
      requireText: d.company.slug,
    },
  }

  const dialogProps = d
    ? {
        open: true,
        onCancel: () => setDialog(null),
        onConfirm: confirmAction,
        ...variants[d.kind],
      }
    : { open: false }

  return (
    <div className="pl-page">
      <header className="pl-head">
        <div>
          <h1 className="pl-title">Platform</h1>
          <p className="pl-sub">
            Signed in as {user?.name} — every company using Tech Help.
          </p>
        </div>
        <button className="btn btn-ghost btn-sm" onClick={load}>Refresh</button>
      </header>

      <p className="pl-boundary">
        Counts, company details, and the registration details of anyone
        waiting to be let in. There is no way to open a customer's tickets,
        comments or messages from here — the server does not expose them.
      </p>

      {flash && (
        <p className="pl-flash" role="status">
          {flash}
          <button className="pl-flash-x" onClick={() => setFlash('')}
                  aria-label="Dismiss">✕</button>
        </p>
      )}

      {overview && (
        <section className="pl-stats" aria-label="Totals">
          <Stat label={plural(overview.companies, 'Company', 'Companies')}
                value={overview.companies} />
          <Stat label="Suspended" value={overview.companies_suspended}
                tone={overview.companies_suspended ? 'off' : undefined} />
          <Stat label={plural(overview.users, 'Person', 'People')}
                value={overview.users} />
          <Stat label={plural(overview.tickets, 'Ticket')}
                value={overview.tickets} />
          <Stat label="Open now" value={overview.tickets_open} />
          {PLANS.map((p) => (
            <Stat key={p} label={`On ${p}`} value={overview.by_plan?.[p] ?? 0} />
          ))}
        </section>
      )}

      <nav className="pl-tabs" aria-label="Console sections">
        {[
          ['pending', 'Waiting for you', pending.length],
          ['companies', 'Companies', companies.length],
          ['audit', 'History', 0],
        ].map(([id, label, count]) => (
          <button
            key={id}
            className={`pl-tab${tab === id ? ' is-on' : ''}`}
            onClick={() => setTab(id)}
            aria-current={tab === id ? 'page' : undefined}
          >
            {label}
            {count > 0 && <span className="pl-tab-count">{count}</span>}
          </button>
        ))}
      </nav>

      {tab === 'pending' && (
        <section aria-label="Waiting for approval">
          {pending.length === 0 ? (
            <p className="pl-empty">
              Nothing waiting. New companies that register will appear here
              before anyone in them can sign in.
            </p>
          ) : (
            pending.map((c) => (
              <PendingCard key={c.id} company={c} onDecide={openAction} />
            ))
          )}
        </section>
      )}

      {tab === 'companies' && (
        <section aria-label="Companies">
          {companies.map((c) => (
            <CompanyRow key={c.id} company={c}
                        isOwn={c.name === user?.company}
                        onAction={openAction} />
          ))}
        </section>
      )}

      {tab === 'audit' && (
      <section aria-label="Audit">
        <h2 className="pl-section">What has been changed here</h2>
        {audit.length === 0 ? (
          <p className="pl-empty">
            Nothing yet. Every change made from this console is recorded here,
            with who made it and why.
          </p>
        ) : (
          <ol className="pl-audit">
            {audit.map((row) => (
              <li key={row.id}>
                <span className="pl-audit-when">{shortDate(row.at)}</span>
                <span className="pl-audit-what">
                  <strong>{row.actor}</strong>{' '}
                  {VERBS[row.action] || row.action}{' '}
                  <strong>{row.org_name}</strong>
                  {row.detail && <em> ({row.detail})</em>}
                </span>
                <span className="pl-audit-why">{row.reason}</span>
              </li>
            ))}
          </ol>
        )}
      </section>
      )}

      <ReasonDialog
        {...dialogProps}
        /* The server rejects a plan change that changes nothing with a
           409. Catching it here means the owner sees the button stay
           disabled rather than writing a reason and then being told. */
        blocked={d && d.kind === 'plan' && d.plan === d.company.plan}
        body={
          d && d.kind === 'plan' ? (
            <span className="pl-plan-choice">
              {PLANS.map((p) => (
                <label key={p} className={d.plan === p ? 'is-on' : ''}>
                  <input type="radio" name="plan" value={p}
                         checked={d.plan === p}
                         onChange={() => setDialog({ ...d, plan: p })} />
                  {p}
                </label>
              ))}
            </span>
          ) : dialogProps.body
        }
      />
    </div>
  )
}