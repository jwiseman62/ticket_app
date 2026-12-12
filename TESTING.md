# Tests

Three suites. Run them all with one command each.

```bash
cd backend  && pip install -r requirements-dev.txt && pytest
cd frontend && npm install && npm test        # unit
cd frontend && npx playwright install chromium && npm run test:e2e
```

CI runs all three on every push and pull request
(`.github/workflows/ci.yml`).

---

## What is covered, and why these things

Chosen from what has actually gone wrong in this project rather than from
a coverage number.

### `backend/tests/` — 38 tests, pytest

| File | Covers |
|---|---|
| `test_auth.py` | Sign-in, loose company matching, identical refusals, account lockout |
| `test_tenancy.py` | Cross-company isolation, including the fail-closed guarantee |
| `test_tickets.py` | The ticket lifecycle and who may move it along |
| `test_sales_enquiries.py` | The public form: honeypot, rate limit, who may read them |

`test_tenancy.py` **replaces the old `backend/test_tenancy.py` script**,
which printed results instead of asserting them and carried absolute
paths from the machine it was written on, so it could never have run
anywhere else. Delete the old file.

The suite builds its own SQLite database in a temp directory and seeds
both demo companies, so it needs no service container and cannot touch a
real database. `conftest.py` sets `DATABASE_URL` **before** importing the
application, because `database.py` builds its engine at import time —
that ordering is load bearing, so please don't tidy it.

### `frontend/src/utils/utils.test.js` — 13 tests, Vitest

The pure helpers, which were each copy-pasted into several pages before
being extracted. One wrong edit there is wrong everywhere at once, and
none of it needs a browser.

The date tests freeze the clock and assert local-time behaviour, guarding
the bug where building a date from `toISOString()` rolls over at midnight
UTC — so anyone west of Greenwich sees tomorrow's date for part of their
evening, and a ticket due today reads as overdue.

### `frontend/e2e/smoke.spec.js` — 7 tests × 2 viewports, Playwright

Every one corresponds to a bug this project has actually had:

- **the queue and the guided intake flow** — the product itself;
- **no page scrolls sideways** — a users table 180px too wide once
  dragged the whole document sideways and broke the navbar everywhere at
  once;
- **footer links open at the top** — those links used to open pages 1,600px
  down, because a single-page app never reloads the document and the
  window keeps its scroll offset;
- **an unknown URL says so** — a missing route used to redirect silently to
  the home page, so "the button takes me home" and "the route isn't
  registered" looked identical.

Playwright starts the API and a **production build** of the frontend
itself and waits for each to answer, so `npm run test:e2e` behaves the
same on a laptop as on a runner and there is no sleep-and-hope in the
workflow. The mobile project runs Chromium at a phone's size rather than
WebKit: what is being checked is layout at 390px, not Safari's engine,
and it halves the browser download in CI.

---

## Two known failures, on purpose

**Two `xfail` tests in `test_tickets.py`.** `POST /tickets` does not
validate `requester`, so a Requester can file a ticket attributed to
another person, or to somebody who does not exist. The history still
records who really created it, so there is an audit trail, but every list
and filter reads `requester` and will show the wrong person. It stays
inside the company, so tenancy is not affected.

They are marked `strict=True`, which means the day you fix it the tests
fail *for passing* and you delete the markers. A known bug that CI
remembers is worth more than a green suite that has forgotten about it.

The fix is not to forbid it — staff filing on behalf of someone else is a
real feature — but to restrict it to staff and check the name resolves
inside the company.

**`no page scrolls sideways` on mobile.** Expected to pass on your
repository. It fails in the copy I developed against because that copy's
`styles.css` predates the mobile navbar fix and the users-table card
layout. If it fails for you too, that is worth knowing — check with:

```bash
grep -c "users-table thead" frontend/src/styles.css   # expect 1
grep -c "max-width: 1024px" frontend/src/styles.css   # expect 2
```

Zero means those fixes never landed in the stylesheet you are running.

---

## Worth doing next

`models.py` uses Pydantic v1's `class Config` in six places. Pydantic v2
still accepts it and warns that v3 will not. `pytest.ini` currently
ignores that warning so the output stays readable; the real fix is to
replace each one with `model_config = ConfigDict(...)`.