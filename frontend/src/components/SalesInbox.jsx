import { useState, useEffect, useCallback } from 'react'
import * as api from '../api.js'
import EmptyState from './EmptyState.jsx'
import { smartTime, fullTimestamp } from '../utils/dates.js'

/*
 * Enterprise enquiries from the public pricing page.
 *
 * Only shown to an administrator of the founding organisation. An enquiry
 * belongs to whoever runs Tech Help rather than to any customer, and there
 * is no vendor organisation in this demonstration for it to belong to — so
 * org 1 stands in for one. Without that, every customer's admin would be
 * reading the same prospect list.
 *
 * Handled is derived from a timestamp rather than stored as a flag, the
 * same way archived and deleted are elsewhere in this app: the row says
 * when it was dealt with and by whom, and "outstanding" is simply the
 * absence of that.
 */
export default function SalesInbox() {
  const [enquiries, setEnquiries] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(0)
  const [open, setOpen] = useState(null)
  const [showHandled, setShowHandled] = useState(false)

  const load = useCallback(async () => {
    try {
      setEnquiries(await api.listSalesEnquiries())
      setError('')
    } catch (err) {
      setError(err.message || 'Could not load enquiries.')
      setEnquiries([])
    }
  }, [])

  useEffect(() => { load() }, [load])

  async function toggleHandled(enquiry) {
    setBusy(enquiry.id)
    try {
      await api.setSalesEnquiryHandled(enquiry.id, !enquiry.handled_at)
      await load()
    } catch (err) {
      setError(err.message || 'Could not update that enquiry.')
    } finally {
      setBusy(0)
    }
  }

  if (error) return <div className="alert alert-error">{error}</div>
  if (enquiries === null) return <p className="muted">Loading enquiries…</p>

  const outstanding = enquiries.filter((e) => !e.handled_at)
  const handled = enquiries.filter((e) => e.handled_at)
  const shown = showHandled ? handled : outstanding

  return (
    <div className="sales-inbox">
      <div className="sales-inbox-head">
        <div className="sales-inbox-tabs">
          <button
            type="button"
            className={`tab ${!showHandled ? 'active' : ''}`}
            onClick={() => setShowHandled(false)}
          >
            Outstanding
            {outstanding.length > 0 && <span className="tab-badge">{outstanding.length}</span>}
          </button>
          <button
            type="button"
            className={`tab ${showHandled ? 'active' : ''}`}
            onClick={() => setShowHandled(true)}
          >
            Handled ({handled.length})
          </button>
        </div>
        <button type="button" className="btn btn-secondary btn-sm" onClick={load}>↺</button>
      </div>

      {shown.length === 0 ? (
        <EmptyState
          icon={showHandled ? '📁' : '📭'}
          title={showHandled ? 'Nothing handled yet' : 'No enquiries waiting'}
          body={
            showHandled
              ? 'Enquiries you mark as dealt with move here.'
              : 'Enterprise enquiries from the pricing page arrive here.'
          }
        />
      ) : (
        <ul className="sales-inbox-list">
          {shown.map((e) => {
            const isOpen = open === e.id
            return (
              <li key={e.id} className={`sales-enquiry ${e.handled_at ? 'is-handled' : ''}`}>
                <button
                  type="button"
                  className="sales-enquiry-head"
                  aria-expanded={isOpen}
                  onClick={() => setOpen(isOpen ? null : e.id)}
                >
                  <span className="sales-enquiry-who">
                    <strong>{e.company}</strong>
                    <span className="sales-enquiry-sub">
                      {e.full_name} · {e.job_title}
                    </span>
                  </span>
                  {/* Not .badge: in this design a badge carries a coloured
                      dot and the dot means state. A seat count and a
                      timeline are facts, not states, and borrowing the
                      state vocabulary for them devalues it everywhere. */}
                  <span className="sales-enquiry-facts">
                    <span className="sales-chip">{e.seats} seats</span>
                    <span className="sales-chip">{e.timeline}</span>
                  </span>
                  <span className="sales-enquiry-when" title={fullTimestamp(e.created_at)}>
                    {smartTime(e.created_at)}
                  </span>
                </button>

                {isOpen && (
                  <div className="sales-enquiry-body">
                    <dl className="sales-enquiry-facts-list">
                      <div><dt>Email</dt><dd><a href={`mailto:${e.work_email}`}>{e.work_email}</a></dd></div>
                      <div><dt>Country</dt><dd>{e.country}</dd></div>
                      <div><dt>Employees</dt><dd>{e.company_size}</dd></div>
                      <div><dt>Uses today</dt><dd>{e.current_tool}</dd></div>
                    </dl>
                    <p className="sales-enquiry-message">{e.message}</p>
                    <div className="sales-enquiry-actions">
                      {e.handled_at && (
                        <span className="muted">
                          Handled by {e.handled_by} · {smartTime(e.handled_at)}
                        </span>
                      )}
                      <button
                        type="button"
                        className={`btn btn-sm ${e.handled_at ? 'btn-secondary' : 'btn-primary'}`}
                        disabled={busy === e.id}
                        onClick={() => toggleHandled(e)}
                      >
                        {busy === e.id
                          ? 'Saving…'
                          : e.handled_at ? 'Reopen' : 'Mark handled'}
                      </button>
                    </div>
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}