import { describe, it, expect, vi, afterEach } from 'vitest'

import { ticketRef } from './tickets.js'
import { roleLabel, canHaveLevel, ROLE_OPTIONS, ROLE_VALUES } from './roles.js'
import { isOverdue, dueLabel, todayISO } from './dates.js'

/*
 * Unit tests for the pure helpers.
 *
 * These three modules exist because each of them used to be copy-pasted
 * into several pages, so a change meant finding every copy. That makes
 * them exactly the right place for tests: one wrong edit here is wrong
 * everywhere at once, and none of it needs a browser to check.
 */

describe('ticketRef', () => {
  it('prefers the short reference people actually quote', () => {
    expect(ticketRef({ id: 42, ref: 'TK-AC43' })).toBe('TK-AC43')
  })

  it('falls back to the old sequential form for tickets older than refs', () => {
    expect(ticketRef({ id: 7 })).toBe('TKT-007')
    expect(ticketRef(7)).toBe('TKT-007')
  })

  it('returns an empty string rather than "TKT-undefined"', () => {
    expect(ticketRef(null)).toBe('')
    expect(ticketRef(undefined)).toBe('')
  })
})

describe('roleLabel', () => {
  it('renames the stored values without changing them', () => {
    expect(roleLabel('Requester')).toBe('User')
    expect(roleLabel('Both')).toBe('Admin')
    expect(roleLabel('Technician')).toBe('Technician')
  })

  it('passes an unknown role through instead of blanking it', () => {
    // If a fourth role is ever added, an unlabelled one should still be
    // legible in the interface rather than rendering as nothing.
    expect(roleLabel('Owner')).toBe('Owner')
    expect(roleLabel('')).toBe('')
  })

  it('offers a label for every stored value', () => {
    expect(ROLE_OPTIONS.map((o) => o.value)).toEqual(ROLE_VALUES)
    for (const option of ROLE_OPTIONS) {
      expect(option.label).toBeTruthy()
      expect(option.blurb).toBeTruthy()
    }
  })
})

describe('canHaveLevel', () => {
  it('is for staff only — a level on a requester means nothing', () => {
    expect(canHaveLevel('Technician')).toBe(true)
    expect(canHaveLevel('Both')).toBe(true)
    expect(canHaveLevel('Requester')).toBe(false)
  })
})

describe('due dates', () => {
  afterEach(() => { vi.useRealTimers() })

  /** Freeze local time, which is what these functions compare against. */
  const freeze = (iso) => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(`${iso}T12:00:00`))
  }

  it('reads the clock in local time, not UTC', () => {
    // The bug this guards: building the date from toISOString() rolls over
    // at midnight UTC, so anyone west of Greenwich sees tomorrow's date
    // for part of their evening — and a ticket due today reads overdue.
    freeze('2026-03-14')
    expect(todayISO()).toBe('2026-03-14')
  })

  it('counts a past due date as overdue', () => {
    freeze('2026-03-14')
    expect(isOverdue({ due_date: '2026-03-13', status: 'Open' })).toBe(true)
  })

  it('does not call today overdue', () => {
    freeze('2026-03-14')
    expect(isOverdue({ due_date: '2026-03-14', status: 'Open' })).toBe(false)
  })

  it('never calls a closed ticket overdue', () => {
    // Closed late is still closed. Leaving it red forever means the
    // overdue count stops meaning "needs attention".
    freeze('2026-03-14')
    expect(isOverdue({ due_date: '2026-01-01', status: 'Closed' })).toBe(false)
  })

  it('treats a ticket with no due date as not overdue', () => {
    freeze('2026-03-14')
    expect(isOverdue({ due_date: '', status: 'Open' })).toBe(false)
    expect(isOverdue(null)).toBe(false)
  })

  it('puts the due date in words', () => {
    freeze('2026-03-14')
    expect(dueLabel('2026-03-14')).toBe('due today')
    expect(dueLabel('2026-03-15')).toBe('due tomorrow')
    expect(dueLabel('2026-03-13')).toBe('1 day overdue')
    expect(dueLabel('2026-03-11')).toBe('3 days overdue')
    expect(dueLabel('')).toBe('')
  })
})