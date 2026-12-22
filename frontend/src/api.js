/**
 * API base URL.
 *
 * Locally this stays '/api', which the Vite dev server proxies to
 * localhost:8000 (see vite.config.js). That proxy exists only in dev, so a
 * deployed build pointing at a separate backend must be built with
 * VITE_API_URL set to the API's absolute origin, e.g.
 *
 *     VITE_API_URL=https://ticket-api.onrender.com
 *
 * Vite inlines env vars at BUILD time, not runtime — changing it means
 * rebuilding, not just restarting.
 *
 * If you later serve the frontend from FastAPI itself (single service),
 * leave VITE_API_URL unset and drop the /api prefix instead.
 */
const BASE = (import.meta.env.VITE_API_URL || '/api').replace(/\/$/, '')

/** True when this build is a public demo: enables the one-click logins. */
export const DEMO_MODE =
  String(import.meta.env.VITE_DEMO_MODE || '').toLowerCase() === 'true'

/** Accounts advertised on the login page. Must match backend/seed_demo.py.
 *
 *  Two companies, and the SAME usernames in both — that is the point. Sign
 *  in as northwind/demo.admin and then globex/demo.admin and you are two
 *  different people who cannot see each other's tickets. With one company
 *  you could not tell isolation from there being nothing to isolate. */
export const DEMO_COMPANIES = [
  { slug: 'northwind', name: 'Northwind Traders',
    blurb: 'The main demo — full of tickets, chat and history' },
  { slug: 'globex', name: 'Globex Corporation',
    blurb: 'A second company. Nothing here is visible from Northwind' },
]

export const DEMO_ACCOUNTS = [
  { username: 'demo.admin', password: 'demo1234', role: 'Both',
    blurb: 'Everything, plus user management and access codes' },
  { username: 'demo.tech',  password: 'demo1234', role: 'Technician',
    blurb: 'Claim, work and close any ticket' },
  { username: 'demo.user',  password: 'demo1234', role: 'Requester',
    blurb: 'File tickets and follow your own' },
]

/**
 * Is the API awake? Used to show a "waking up" notice during a free-tier
 * cold start rather than letting the page look broken.
 * Never throws — a failure just means "not reachable yet".
 */
export async function ping() {
  try {
    const res = await fetch(`${BASE}/health`, { method: 'GET' })
    return res.ok
  } catch {
    return false
  }
}

function getToken() {
  return localStorage.getItem('token')
}

/**
 * FastAPI returns validation errors (422) as an ARRAY of objects, not a
 * string. Passing that straight into new Error() produced "[object Object]",
 * and rendering it in JSX would crash React outright. This normalises any
 * error shape into readable text.
 */
function extractError(payload, fallback) {
  const detail = payload?.detail
  if (!detail) return fallback
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)
      && typeof detail.message === 'string') {
    return detail.message
  }
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : null
        const msg = (d.msg || '').replace(/^Value error,\s*/, '')
        return field && field !== 'body' ? `${field}: ${msg}` : msg
      })
      .filter(Boolean)
      .join(' · ') || fallback
  }
  return fallback
}

/**
 * A fetch that never resolves produces a bare TypeError("Failed to fetch"),
 * which tells the user nothing. In practice it means one of: the API is
 * asleep or down, or the browser blocked the response because the API's
 * CORS_ORIGINS doesn't list this exact origin — and note that
 * http://localhost and http://127.0.0.1 count as different origins.
 */
const NETWORK_ERROR =
  "Can't reach the server. It may still be waking up — try again in a moment."

async function safeFetch(url, options) {
  try {
    return await fetch(url, options)
  } catch {
    throw new Error(NETWORK_ERROR)
  }
}

async function request(path, options = {}) {
  const token = getToken()
  const headers = {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...options.headers,
  }
  const res = await safeFetch(`${BASE}${path}`, { ...options, headers })
  if (!res.ok) {
    const payload = await res.json().catch(() => null)
    const err = new Error(extractError(payload, res.statusText || 'Request failed'))
    // Some failures carry structured data the caller needs to act on — the
    // verification challenge, for instance, returns the username and a
    // masked address. extractError flattens to a string, so keep the
    // original alongside it.
    err.status = res.status
    err.detail = payload?.detail
    throw err
  }
  const ct = res.headers.get('content-type') ?? ''
  return ct.includes('application/json') ? res.json() : res
}

// ── Auth ─────────────────────────────────────────────────────────── //

export function login(company, username, password) {
  const body = new URLSearchParams({ company, username, password, grant_type: 'password' })
  return safeFetch(`${BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
  }).then(async (res) => {
    if (!res.ok) {
      const payload = await res.json().catch(() => null)
      const err = new Error(extractError(payload, 'Login failed'))
      // Login has its own fetch rather than going through request(), so it
      // has to attach the structured detail itself. The verification
      // challenge arrives this way: a 403 whose detail is an object, not a
      // message to show the user.
      err.status = res.status
      err.detail = payload?.detail
      throw err
    }
    return res.json()
  })
}

export const register = (company, name, email, password, requestedRole = '',
                         companyPlan = 'starter') =>
  request('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ company, name, email, password,
                           requested_role: requestedRole,
                           company_plan: companyPlan }),
  })

/** The three tiers, for the signup form. Fetched rather than hardcoded so a
 *  price change in main.py can't leave this page quietly out of date. */
export const listPlansPublic = () => request('/plans')

// ── Invite codes ──────────────────────────────────────────────────── //

export const listInvites = () => request('/invites')

export const createInvite = (data) =>
  request('/invites', { method: 'POST', body: JSON.stringify(data) })

export const revokeInvite = (id) =>
  request(`/invites/${id}`, { method: 'DELETE' })

export const redeemInvite = (code) =>
  request('/invites/redeem', { method: 'POST', body: JSON.stringify({ code }) })

export const listPendingRequests = () => request('/users/pending')

export const updateUserEmail = (id, email) =>
  request(`/users/${id}/email`, { method: 'PUT', body: JSON.stringify({ email }) })

export const updateUserRole = (id, role) =>
  request(`/users/${id}/role`, { method: 'PUT', body: JSON.stringify({ role }) })

// ── Onboarding ────────────────────────────────────────────────────── //

export const markOnboarded = () => request('/account/onboarded', { method: 'POST' })

export const replayTour = () => request('/account/replay-tour', { method: 'POST' })

// ── Subscription plans ────────────────────────────────────────────── //

/* The plan list is public — the pricing page is readable signed out. */
export const listPlans = () => request('/plans')

export const getMyPlan = () => request('/account/plan')

export const setMyPlan = (plan) =>
  request('/account/plan', { method: 'POST', body: JSON.stringify({ plan }) })

export const setUserPlan = (id, plan) =>
  request(`/users/${id}/plan`, { method: 'PATCH', body: JSON.stringify({ plan }) })

/* Technician level — descriptive, admin-set. */
export const setUserLevel = (id, tech_level) =>
  request(`/users/${id}/level`, { method: 'PATCH', body: JSON.stringify({ tech_level }) })

// ── Terms of service ──────────────────────────────────────────────── //

/* Both of these stay reachable while the acceptance gate is up; every other
   endpoint returns 403 until the current version is on the account. */

export const termsStatus = () => request('/terms/status')

export const acceptTerms = () => request('/terms/accept', { method: 'POST' })

// ── Users ─────────────────────────────────────────────────────────── //

export const getMe = () => request('/auth/me')

export const listUsers = () => request('/users')

export const resetUserPassword = (id, password) =>
  request(`/users/${id}/password`, { method: 'PUT', body: JSON.stringify({ password }) })

export const changeMyPassword = (password) =>
  request('/users/me/password', { method: 'PUT', body: JSON.stringify({ password }) })

export const createUser = (body) =>
  request('/users', { method: 'POST', body: JSON.stringify(body) })

export const deleteUser = (id) => request(`/users/${id}`, { method: 'DELETE' })

// ── Tickets ───────────────────────────────────────────────────────── //

export const listTickets = (params = {}) =>
  request(`/tickets?${new URLSearchParams(params)}`)

export const getTicket = (id) => request(`/tickets/${id}`)

export const createTicket = (data) =>
  request('/tickets', { method: 'POST', body: JSON.stringify(data) })

export const updateTicket = (id, data) =>
  request(`/tickets/${id}`, { method: 'PUT', body: JSON.stringify(data) })

export const deleteTicket = (id) => request(`/tickets/${id}`, { method: 'DELETE' })

export const claimTicket = (id) =>
  request(`/tickets/${id}/claim`, { method: 'POST' })

export const setTicketStatus = (id, status) =>
  request(`/tickets/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status }) })

export async function exportCsv(params = {}) {
  const token = getToken()
  const res = await fetch(`${BASE}/tickets/export/csv?${new URLSearchParams(params)}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error('Export failed')
  const blob = await res.blob()
  const url  = URL.createObjectURL(blob)
  const a    = document.createElement('a')
  a.href     = url
  a.download = 'tickets.csv'
  a.click()
  URL.revokeObjectURL(url)
}

export const getStats = () => request('/stats')

// ── Chat ──────────────────────────────────────────────────────────── //
//
// Polled, not socketed — see the note in main.py. chatPoll() is the one the
// widget calls on a timer; it returns everything the badge and thread list
// need in a single request.

export const chatPoll = () => request('/chat/poll')

export const listConversations = (includeClosed = false) =>
  request(`/chat/conversations?include_closed=${includeClosed}`)

export const startConversation = (body) =>
  request('/chat/conversations', { method: 'POST', body: JSON.stringify(body) })

/** Who you can message. Staff are listed first. */
export const listChatPeople = (search = '') =>
  request(`/chat/people?search=${encodeURIComponent(search)}`)

/** `afterId` of 0 fetches the whole thread; anything else fetches new ones. */
export const listMessages = (conversationId, afterId = 0) =>
  request(`/chat/conversations/${conversationId}/messages?after_id=${afterId}`)

export const sendMessage = (conversationId, body) =>
  request(`/chat/conversations/${conversationId}/messages`, {
    method: 'POST', body: JSON.stringify({ body }),
  })

export const closeConversation = (conversationId) =>
  request(`/chat/conversations/${conversationId}/close`, { method: 'POST' })

// ── Email verification ────────────────────────────────────────────── //

// The company travels with both of these. Usernames are unique per
// company, not globally, so without it the server cannot tell which
// account a code belongs to — and, because it binds the company before
// touching the users table, could not look one up at all.
export const verifyCode = (company, username, code) =>
  request('/auth/verify', {
    method: 'POST',
    body: JSON.stringify({ company, username, code }),
  })

export const resendCode = (company, username) =>
  request('/auth/resend-code', {
    method: 'POST',
    body: JSON.stringify({ company, username }),
  })

// ── Announcements ─────────────────────────────────────────────────── //
//
// One announcement is pinned to the dashboard at a time; the rest are
// history. Everyone with an account can read; only technicians and admins
// can write.

export const getCurrentAnnouncement = () => request('/announcements/current')

export const listAnnouncements = () => request('/announcements')

export const createAnnouncement = (body) =>
  request('/announcements', { method: 'POST', body: JSON.stringify(body) })

export const updateAnnouncement = (id, body) =>
  request(`/announcements/${id}`, { method: 'PUT', body: JSON.stringify(body) })

export const retireAnnouncement = (id) =>
  request(`/announcements/${id}/retire`, { method: 'POST' })

export const deleteAnnouncement = (id) =>
  request(`/announcements/${id}`, { method: 'DELETE' })

// ── Archive and trash ─────────────────────────────────────────────── //
//
// Closed tickets leave the dashboard after a grace period but are kept
// indefinitely and searchable here. Deleting one puts it in the trash,
// which empties itself after the retention window.

export const listArchive = (params = {}) =>
  request(`/tickets/archive?${new URLSearchParams(params)}`)

export const listTrash = () => request('/tickets/trash')

export const restoreTicket = (id) =>
  request(`/tickets/${id}/restore`, { method: 'POST' })

export const deleteTicketPermanently = (id) =>
  request(`/tickets/${id}/permanent`, { method: 'DELETE' })

export const purgeDeletedTickets = () =>
  request('/tickets/purge-deleted', { method: 'POST' })

// ── Comments ──────────────────────────────────────────────────────── //

export const listComments = (ticketId) => request(`/tickets/${ticketId}/comments`)

export const addComment = (ticketId, body) =>
  request(`/tickets/${ticketId}/comments`, { method: 'POST', body: JSON.stringify({ body }) })

export const deleteComment = (commentId) =>
  request(`/comments/${commentId}`, { method: 'DELETE' })

// ── Attachments ───────────────────────────────────────────────────── //

export const listAttachments = (ticketId) => request(`/tickets/${ticketId}/attachments`)

export async function uploadAttachment(ticketId, file) {
  const token = getToken()
  const fd = new FormData()
  fd.append('file', file)
  // Note: no Content-Type header — the browser sets the multipart boundary.
  const res = await fetch(`${BASE}/tickets/${ticketId}/attachments`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: fd,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || 'Upload failed')
  }
  return res.json()
}

export const deleteAttachment = (attachmentId) =>
  request(`/attachments/${attachmentId}`, { method: 'DELETE' })

export async function downloadAttachment(attachmentId, filename) {
  const token = getToken()
  const res = await fetch(`${BASE}/attachments/${attachmentId}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error('Download failed')
  const blob = await res.blob()
  const url  = URL.createObjectURL(blob)
  const a    = document.createElement('a')
  a.href     = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/** Returns an object URL for inline image previews. Caller must revoke it. */
export async function fetchAttachmentBlobUrl(attachmentId) {
  const token = getToken()
  const res = await fetch(`${BASE}/attachments/${attachmentId}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error('Preview failed')
  return URL.createObjectURL(await res.blob())
}

// ── Knowledge base ────────────────────────────────────────────────── //

export const listArticles = (params = {}) =>
  request(`/articles?${new URLSearchParams(params)}`)

export const getArticle = (id) => request(`/articles/${id}`)

export const suggestArticles = (params = {}) =>
  request(`/articles/suggest?${new URLSearchParams(params)}`)

export const createArticle = (data) =>
  request('/articles', { method: 'POST', body: JSON.stringify(data) })

export const updateArticle = (id, data) =>
  request(`/articles/${id}`, { method: 'PUT', body: JSON.stringify(data) })

export const deleteArticle = (id) =>
  request(`/articles/${id}`, { method: 'DELETE' })


/* ── Enterprise enquiries ────────────────────────────────────────────
 *
 * submitSalesEnquiry is the only write in this file the server accepts
 * without a token: the pricing page is public and a prospective customer
 * has no account yet. request() still attaches one if the browser happens
 * to hold it — someone already signed in can use the form too — and the
 * endpoint ignores it either way.
 *
 * Because it is an unauthenticated write on a public page, bots will find
 * it. The server rate-limits per client address and the form carries a
 * honeypot field. */

export const submitSalesEnquiry = (body) =>
  request('/sales-enquiries', { method: 'POST', body: JSON.stringify(body) })

export const listSalesEnquiries = () => request('/sales-enquiries')

export const salesEnquiryCount = () => request('/sales-enquiries/count')

export const setSalesEnquiryHandled = (id, handled) =>
  request(`/sales-enquiries/${id}`, { method: 'PATCH', body: JSON.stringify({ handled }) })


/* ── Platform console ─────────────────────────────────────────────────
 *
 * The vendor's view of its customers, not a customer's view of anything.
 * Every one of these returns 404 — not 403 — for an account that is not a
 * platform owner, so a customer's admin poking at /platform/companies
 * learns nothing about whether such a thing exists.
 *
 * Note the absence of any "read a company's tickets" call. The server has
 * no endpoint for it; these return counts and company metadata only. */

export const platformOverview = () => request('/platform/overview')

export const platformCompanies = () => request('/platform/companies')

export const platformAudit = () => request('/platform/audit')

export const suspendCompany = (id, reason) =>
  request(`/platform/companies/${id}/suspend`,
          { method: 'POST', body: JSON.stringify({ reason }) })

export const reactivateCompany = (id, reason) =>
  request(`/platform/companies/${id}/reactivate`,
          { method: 'POST', body: JSON.stringify({ reason }) })

export const changeCompanyPlan = (id, plan, reason) =>
  request(`/platform/companies/${id}/plan`,
          { method: 'PATCH', body: JSON.stringify({ plan, reason }) })

/** Irreversible. `confirmSlug` must equal the company's slug exactly. */
export const deleteCompany = (id, confirmSlug, reason) =>
  request(`/platform/companies/${id}`,
          { method: 'DELETE',
            body: JSON.stringify({ confirm_slug: confirmSlug, reason }) })


/* ── Account recovery ─────────────────────────────────────────────────
 *
 * The company travels with the password calls for the same reason it
 * does with sign-in: a username identifies somebody only within one
 * company. Username lookup is the exception — not knowing the company
 * is the problem being solved — so it takes an address and nothing
 * else, and answers into the mailbox rather than into the response. */

/** Whether this deployment can send mail at all. */
export const recoveryOptions = () => request('/auth/recovery')

export const forgotPassword = (company, username) =>
  request('/auth/forgot-password', {
    method: 'POST',
    body: JSON.stringify({ company, username }),
  })

export const resetPassword = (company, username, code, newPassword) =>
  request('/auth/reset-password', {
    method: 'POST',
    body: JSON.stringify({
      company, username, code, new_password: newPassword,
    }),
  })

export const forgotUsername = (email) =>
  request('/auth/forgot-username', {
    method: 'POST',
    body: JSON.stringify({ email }),
  })


/* ── The approval queue ───────────────────────────────────────────────
 *
 * Companies registered from outside wait here. The list carries
 * registration details only — who applied, how to reach them, what they
 * asked for — because that is all an approval decision needs and a
 * pending company has nothing else to show: it cannot be signed in to,
 * so it has no tickets yet. */

export const platformPending = () => request('/platform/pending')

export const approveCompany = (id, note = '') =>
  request(`/platform/companies/${id}/approve`,
          { method: 'POST', body: JSON.stringify({ note }) })

export const rejectCompany = (id, reason) =>
  request(`/platform/companies/${id}/reject`,
          { method: 'POST', body: JSON.stringify({ reason }) })