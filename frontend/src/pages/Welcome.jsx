import { useState } from 'react'
import { useNavigate, Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { useToast } from '../context/ToastContext.jsx'
import * as api from '../api.js'
import { roleLabel } from '../utils/roles.js'

/*
 * The welcome tour, shown once after a first sign-in.
 *
 * Deliberately not a blocking gate like TermsGate: the terms have to be
 * accepted, a tutorial does not, and trapping someone in an introduction to
 * software they are trying to use is a bad first impression. Skip is on
 * every step and counts the same as finishing — the tour is offered once,
 * not completed.
 *
 * Content is per role because the three roles barely overlap: a User files
 * tickets and never sees the queue, a Technician lives in the queue, and an
 * Admin additionally owns the people and the company's plan.
 */

/** Steps for each stored role. Keyed by the stored value, not the label. */
const TOURS = {
  Requester: [
    {
      icon: '🎫',
      title: 'Raise a ticket',
      body: 'Tickets live under "Get help". Pick the category that fits and '
          + 'you get a few questions tailored to it — answering them properly '
          + 'is the single biggest thing you can do to get a fast fix, '
          + 'because it saves a technician asking.',
      hint: 'There is a confirmation step before anything is submitted, so '
          + 'you can read it back.',
      to: '/new',
      cta: 'File one now',
    },
    {
      icon: '🔎',
      title: 'Check before you file',
      body: 'As you describe the problem the knowledge base suggests articles '
          + 'that match. A good number of tickets are answered by one of them '
          + 'in less time than filing takes.',
      to: '/kb',
      cta: 'Browse the knowledge base',
    },
    {
      icon: '📊',
      title: 'Follow what you raised',
      body: 'Your dashboard shows what is open, in progress and recently '
          + 'closed. Open any ticket to add a comment or attach a screenshot '
          + '— the technician sees it immediately.',
      to: '/dashboard',
      cta: 'Open my dashboard',
    },
    {
      icon: '💬',
      title: 'Ask without filing',
      body: 'The chat bubble in the bottom corner reaches whichever technician '
          + 'is free. It follows you around the app and keeps its place as you '
          + 'move between pages. Good for "is this worth a ticket?".',
    },
  ],

  Technician: [
    {
      icon: '📥',
      title: 'The queue is yours',
      body: 'Tickets shows everything at your company, not only what you have '
          + 'been assigned. Unclaimed tickets are the ones waiting on somebody '
          + '— claiming one puts your name on it and moves it to In Progress.',
      to: '/tickets',
      cta: 'Open the queue',
    },
    {
      icon: '🛠',
      title: 'Working one',
      body: 'Inside a ticket you have the requester’s survey answers, the '
          + 'full history of who changed what and when, comments the requester '
          + 'can see, and attachments. The history is append-only, so it is '
          + 'worth trusting.',
    },
    {
      icon: '📦',
      title: 'Closing and the archive',
      body: 'A closed ticket stays on the dashboard for a day before moving to '
          + 'the archive, so the numbers reflect the week you have actually '
          + 'had. Deleting is reversible for 30 days — only an administrator '
          + 'can remove something permanently.',
      to: '/archive',
      cta: 'See the archive',
    },
    {
      icon: '💬',
      title: 'The helpdesk queue',
      body: 'The chat bubble shows how many conversations are waiting to be '
          + 'picked up as well as your unread count. The bubble pulses when '
          + 'that number goes up, so you can leave it collapsed.',
    },
    {
      icon: '📚',
      title: 'Write the article',
      body: 'If you answer the same question twice, write it up in the '
          + 'knowledge base. It gets suggested to requesters while they are '
          + 'filing, which is the only reliable way to make a recurring ticket '
          + 'stop recurring.',
      to: '/kb',
      cta: 'Knowledge base',
    },
  ],

  Both: [
    {
      icon: '👋',
      title: 'You can do everything a technician can',
      body: 'Claim tickets, work them, close them, and use the messenger. '
          + 'Everything below is what you have on top of that.',
      to: '/tickets',
      cta: 'Open the queue',
    },
    {
      icon: '👥',
      title: 'People and roles',
      body: 'Admin → People is where accounts are created, roles are changed '
          + 'and technicians get a level. Levels are descriptive — Level 1 and '
          + 'a Manager can do exactly the same things in this application. '
          + 'Access comes from the role.',
      to: '/admin',
      cta: 'Open the admin page',
    },
    {
      icon: '🎟',
      title: 'Access codes',
      body: 'Rather than creating accounts for people, issue an access code. '
          + 'They register themselves with their own password and redeem the '
          + 'code to get the role it grants. Nobody has to send a password to '
          + 'anybody.',
    },
    {
      icon: '📣',
      title: 'Announcements',
      body: 'Posted announcements appear above everyone’s dashboard, and '
          + 'the newest one that has not been retired is the one on display. '
          + 'Critical ones are styled to look it, so save that for when it is '
          + 'true.',
      to: '/announcements',
      cta: 'Post one',
    },
    {
      icon: '🏢',
      title: 'Your company',
      body: 'Everything here belongs to your company and nobody outside it can '
          + 'see any of it. The subscription is the company’s rather than '
          + 'yours, so any administrator can change it — and in this '
          + 'demonstration nothing is actually restricted on any plan.',
      to: '/pricing',
      cta: 'See the plans',
    },
  ],
}

/** An extra first step for whoever created the company. */
const FOUNDER_STEP = {
  icon: '🚀',
  title: 'This company is yours',
  body: 'You created it, so you are its administrator. Nobody else can see '
      + 'any of it until you invite them — and the quickest way to do that is '
      + 'an access code from the admin page, which lets people register '
      + 'themselves.',
  to: '/admin',
  cta: 'Invite the team',
}

export default function Welcome() {
  const { user, markOnboarded } = useAuth()
  const navigate = useNavigate()
  const toast    = useToast()

  const [step,   setStep]   = useState(0)
  const [saving, setSaving] = useState(false)

  const steps = [
    ...(user?.foundedCompany ? [FOUNDER_STEP] : []),
    ...(TOURS[user?.role] || TOURS.Requester),
  ]

  const current = steps[step]
  const last    = step === steps.length - 1

  /** Finishing and skipping are the same thing: the tour was offered. */
  async function done(destination = '/dashboard') {
    if (saving) return
    setSaving(true)
    try {
      await api.markOnboarded()
      markOnboarded()
    } catch {
      // Not worth blocking on. Worst case it is offered once more.
      markOnboarded()
    }
    toast.success('You can replay this any time from your profile.')
    navigate(destination, { replace: true })
  }

  if (!current) return null

  return (
    <div className="tour-page">
      <div className="tour-card">
        <header className="tour-head">
          <div>
            <p className="tour-eyebrow">
              Welcome{user?.name ? `, ${user.name}` : ''}
              {user?.company ? ` · ${user.company}` : ''}
            </p>
            <h1>Getting started as {roleLabel(user?.role) || 'a user'}</h1>
          </div>
          <button type="button" className="btn btn-ghost btn-sm"
                  disabled={saving} onClick={() => done()}>
            Skip
          </button>
        </header>

        <ol className="tour-progress" aria-label="Progress">
          {steps.map((s, i) => (
            <li key={s.title}
                className={i === step ? 'is-current' : i < step ? 'is-done' : ''}>
              <button type="button" onClick={() => setStep(i)}
                      aria-current={i === step ? 'step' : undefined}
                      aria-label={`Step ${i + 1}: ${s.title}`} />
            </li>
          ))}
        </ol>

        <div className="tour-body">
          <span className="tour-icon" aria-hidden="true">{current.icon}</span>
          <h2>{current.title}</h2>
          <p>{current.body}</p>
          {current.hint && <p className="tour-hint">{current.hint}</p>}
          {current.to && (
            <button type="button" className="btn btn-secondary btn-sm"
                    disabled={saving} onClick={() => done(current.to)}>
              {current.cta} →
            </button>
          )}
        </div>

        <footer className="tour-foot">
          <span className="tour-count">Step {step + 1} of {steps.length}</span>
          <div className="tour-actions">
            {step > 0 && (
              <button type="button" className="btn btn-ghost btn-sm"
                      onClick={() => setStep(step - 1)}>
                Back
              </button>
            )}
            {last ? (
              <button type="button" className="btn btn-primary"
                      disabled={saving} onClick={() => done()}>
                {saving ? 'Finishing…' : 'Start using Tech Help'}
              </button>
            ) : (
              <button type="button" className="btn btn-primary"
                      onClick={() => setStep(step + 1)}>
                Next
              </button>
            )}
          </div>
        </footer>
      </div>

      <p className="tour-footnote">
        Changed your mind? <Link to="/dashboard">Go straight to the dashboard</Link>.
      </p>
    </div>
  )
}