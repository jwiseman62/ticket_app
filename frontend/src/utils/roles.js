/*
 * Role vocabulary — the one place that translates stored values into words
 * people read.
 *
 * The database stores three roles: "Requester", "Technician" and "Both".
 * Those strings are load-bearing: roughly two dozen permission checks compare
 * against them, including the common `role !== 'Requester'` test for "is this
 * person staff". Renaming the stored value would mean getting every one of
 * those right, and missing a single `!==` would silently promote every user
 * to staff. So the stored values never change and only the labels do.
 *
 * "Both" is the admin role; it reads as a leftover from when the field meant
 * "requester and technician", and nobody says "both" out loud.
 *
 * NOTE: "Requester" also appears as a TICKET field — the person who raised a
 * given ticket. That is a different thing from the role and keeps its own
 * name, because "User: alex.kim" on a ticket would not tell you that alex is
 * the one who reported it.
 */

export const ROLE_VALUES = ['Requester', 'Technician', 'Both']

const LABELS = {
  Requester:  'User',
  Technician: 'Technician',
  Both:       'Admin',
}

const BLURBS = {
  Requester:  'Can file tickets and follow their own.',
  Technician: 'Can pick up, work, close and delete any ticket.',
  Both:       'Full admin — manages users, roles and the knowledge base.',
}

/** What to call a stored role in the interface. */
export function roleLabel(role) {
  return LABELS[role] || role || ''
}

/** One line describing what a role can do. */
export function roleBlurb(role) {
  return BLURBS[role] || ''
}

/** For <select> and radio groups: stored value plus the label to show. */
export const ROLE_OPTIONS = ROLE_VALUES.map((value) => ({
  value,
  label: LABELS[value],
  blurb: BLURBS[value],
}))

/*
 * Technician levels.
 *
 * Purely descriptive — permissions come from `role`, never from this. A
 * Level 1 technician and a Manager can do exactly the same things in the
 * application; the level says where someone sits on the team, which is
 * what you want on a profile and in a list of people to message.
 */

export const TECH_LEVELS = ['Level 1', 'Level 2', 'Level 3', 'Manager']

const LEVEL_BLURBS = {
  'Level 1': 'First line — password resets, peripherals, software installs.',
  'Level 2': 'Second line — escalations, networking, identity and endpoints.',
  'Level 3': 'Third line — infrastructure, automation and incident response.',
  'Manager': 'Runs the desk — service levels, the rota and the team.',
}

export function levelBlurb(level) {
  return LEVEL_BLURBS[level] || ''
}

/** Levels only mean anything for staff, and only technicians carry one. */
export function canHaveLevel(role) {
  return role === 'Technician' || role === 'Both'
}