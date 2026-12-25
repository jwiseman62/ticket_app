# Performance

What happens to Tech Help as the data grows, measured rather than
guessed — and what was changed as a result.

Everything here is reproducible with the scripts in `backend/bench/`.

---

## How to run it

The numbers below are from PostgreSQL. **Do not benchmark against
SQLite** — it serialises writes, so any concurrency result is a property
of SQLite rather than of this application. And **do not benchmark the
deployed site**: Render's free tier sleeps, cold-starts and caps CPU, so
you would be measuring Render.

```bash
createdb techhelp_bench
export DATABASE_URL="postgresql://localhost/techhelp_bench"
export SECRET_KEY=dev DEMO_MODE=false

cd backend
python bench/seed_bench.py --companies 200 --users 25 --tickets 250
python bench/profile_queries.py

# concurrency needs a real server
uvicorn main:app --port 8000          # terminal 1
python bench/load.py --clients 16     # terminal 2
```

`seed_bench.py` refuses to run unless the database name contains `bench`
or `test`.

| | |
|---|---|
| Host | 2 vCPU, PostgreSQL 16, loopback |
| Data | 200 companies, 5,001 users, 50,000 tickets, 99,782 comments |
| Seed time | 4.9s |

Absolute latency and requests per second are properties of that box, and
vary 20–30% run to run. **Query counts and growth curves are properties
of the code**, and those are the numbers worth acting on.

---

## Fixed: the ticket list had no ceiling

`GET /tickets` called `_live(db).all()` — loading every ticket in the
company into Python, then filtering *there*. No `LIMIT`, no pagination,
and search and status filters never reached SQL.

**Before**, cost was exactly linear in company size:

| Tickets in the company | p50 | Response |
|---:|---:|---:|
| 250 | 14 ms | 52 kB |
| 1,000 | 28 ms | 296 kB |
| 5,000 | 145 ms | 1.6 MB |
| 20,000 | 538 ms | 6.6 MB |
| 50,000 | **1,600 ms** | **16.7 MB** |

**After** — filters and sort in SQL, 50 rows a page:

| Tickets in the company | p50 | Response |
|---:|---:|---:|
| 250 | 12.8 ms | 27.9 kB |
| 1,000 | 14.4 ms | 27.9 kB |
| 5,000 | 17.8 ms | 27.9 kB |
| 20,000 | 26.0 ms | 27.9 kB |
| 50,000 | **42.0 ms** | **27.9 kB** |

**38× faster and 598× smaller at 50,000 tickets.** The payload is now
constant, because a page is a page. Latency still grows — 12.8 ms to
42 ms across a 200× increase — and that residue is the `COUNT` behind
`total`, which has to scan the filtered set. Sublinear instead of
linear. If that ever matters, the options are an estimated count or
keyset pagination; neither is worth the complexity yet.

Three things changed:

- `_apply_filters` (a Python loop) became `_filtered` (a query that has
  not run yet), so the caller can count it, page it or stream it.
- `GET /tickets` returns `{items, total, limit, offset}` instead of a
  bare array. **This is a breaking change to that endpoint.** A bare
  array cannot say how many rows it is a page *of*, and a client that
  cannot see the total cannot draw a pager.
- The sort moved to the server. It had to: sorting on the client now
  orders the fifty rows it happens to hold, so "highest priority first"
  would mean "highest among these fifty" — worse than not sorting,
  because it looks right.

The ORDER BY always carries an `id` tiebreak. Without it, rows sharing a
priority have no defined order, so one can appear on two pages while
another is never returned. `test_paging_visits_every_row_exactly_once`
walks every sort and pins it.

### The Dashboard was fetching the queue twice

It called `listTickets()` once filtered to display, and once unfiltered
purely to get a number for "showing 12 of 40". Both are gone; the count
comes back with the page.

---

## Fixed: `/stats` loaded the whole table to produce eight numbers

Same disease — `_live(db).all()` and a Python loop — with a small
response hiding the work behind it. Now eight SQL aggregates. The
response shape is unchanged.

| Tickets in the company | `/stats` p50 |
|---:|---:|
| 250 | 19.3 ms |
| 5,000 | 34.4 ms |
| 50,000 | 119.1 ms |

**Worth being honest about this one:** at 250 tickets the rewrite is
*slower* — about 19 ms against 12 ms, because eight round trips beat one
scan only once the scan is large. The win is the shape. The old version
was linear by construction and would have been well over a second at
50,000; this is 119 ms. A company small enough to lose by it loses
7 ms.

---

## Fixed: `Query.count()` ignored the tenancy filter

The most serious thing this exercise found, and it was not a performance
bug at all.

SQLAlchemy's `Query.count()` builds `SELECT count(*) FROM (SELECT ...)`.
The `with_loader_criteria` filter that `database.py` installs does not
reach inside that wrapper, so **every count taken that way spanned all
companies.** On the demo data each company has exactly one admin, and

```python
db.query(UserDB).filter(UserDB.role == "Both").count()   # -> 2
len(db.query(UserDB).filter(UserDB.role == "Both").all()) # -> 1
```

from either company.

That is a disclosure, and it is worse than that: the guard that stops a
company removing its last administrator counts admins. With the leak, a
company with one admin read as a company with two, and the guard opened.

Nine call sites were affected, including both admin guards, a user's own
ticket count, and the chat unread badge. All now go through `tally()`.

Two near-misses worth recording, because both look correct and are not:

```python
q.count()                                   # wrong — wraps the query
q.with_entities(func.count()).scalar()      # wrong — references no entity
q.with_entities(func.count(Model.id))       # right — mapped attribute
```

The criteria attaches to the *mapped entity*. A bare `func.count()` and
a raw `Column` both produce a statement it has nothing to attach to.
`tests/test_tenancy.py` now pins all three forms, plus the last-admin
guard at the level a person would feel it.

---

## Fixed: the rate limiters were per-process

Three throttles — account recovery, invite redemption and sales
enquiries — kept their counters in module-level Python dicts. A dict
lives in one process. With two uvicorn workers each process keeps its
own counters, so the effective limit is multiplied by the worker count,
silently, in the direction that favours whoever is abusing the endpoint.

Now a `rate_limits` table, updated with one atomic upsert so two workers
racing on a key cannot both read 4 and both write 5. Measured with
`--workers 2`, limit 3/hour:

```
request 1 -> 201        bucket_key          hits
request 2 -> 201        -----------------   ----
request 3 -> 201        enquiry:127.0.0.1      8
request 4 -> 429
...                     one counter, both workers
request 8 -> 429
```

Before the change the same run let six through.

The trade is one upsert per throttled request, acceptable only because
the throttled endpoints are the rare ones — sign-up, password reset,
redeeming a code, submitting an enquiry — and never the hot paths. The
check fails **open**: a database hiccup should not lock everybody out of
password reset.

---

## Healthy: no N+1 queries

Every read endpoint issues a constant number of statements regardless of
how much data it returns.

| Endpoint | p50 | p95 | Queries |
|---|---:|---:|---:|
| `GET /tickets` | 14.3 ms | 15.5 ms | 3 |
| `GET /tickets?status=Open` | 14.5 ms | 15.4 ms | 3 |
| `GET /tickets/archive` | 15.4 ms | 16.1 ms | 2 |
| `GET /stats` | 21.6 ms | 22.3 ms | 8 |
| `GET /users` | 10.0 ms | 10.6 ms | 2 |
| `GET /chat/poll` | 8.8 ms | 10.2 ms | 2 |
| `GET /platform/overview` | 46.7 ms | 51.1 ms | 5 |
| `GET /platform/companies` | 60.8 ms | 65.8 ms | 5 |
| `POST /tickets` | 15.7 ms | 16.7 ms | 6 |

`/platform/companies` reports per-company counts for **200 companies in
5 queries**, because the counts are three `GROUP BY` aggregates rather
than a loop. The obvious implementation would have issued 600.

Two of those queries are on every authenticated request: one to load the
user, one for the company-state check added with the approval gate. Both
are primary-key lookups.

---

## Throughput

16 concurrent clients, 4 seconds each, one worker:

| Endpoint | req/s | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| `GET /health` | 1,043 | 12 ms | 32 ms | 47 ms |
| `GET /users` | 162 | 90 ms | 145 ms | 184 ms |
| `GET /tickets` | 100 | 146 ms | 240 ms | 338 ms |
| `GET /stats` | 65 | 230 ms | 350 ms | 396 ms |
| `POST /auth/login` | 33 | 428 ms | 721 ms | 772 ms |
| `GET /platform/companies` | 28 | 512 ms | 780 ms | 903 ms |

`/health` touches nothing and sets the framework ceiling on this box.
Everything else is distance from that.

**Login is slow on purpose and should stay slow.** PBKDF2 is tuned to
cost roughly 100 ms of CPU so that a stolen database is not a list of
passwords. That ceiling is arithmetic, not a bug, and "optimising" it
means weakening it. If sign-in throughput ever matters, add workers.

`/platform/companies` is now the slowest endpoint. It aggregates across
every ticket in the system, so it grows with the *platform* rather than
with any one company. At 200 companies it is fine; at 2,000 it will need
a materialised summary.

---

## Not yet addressed

- **`/tickets/archive` returns 97 kB unpaged** — the same shape as the
  bug fixed above, one page over. Next on merit.
- **Attachments in the database.** `STORE_UPLOADS_IN_DB=true` on
  Render, because the free tier has no persistent disk — correct, and
  not measured here. Rows carrying file bytes make every unfiltered
  read of that table heavier than it looks, so if attachments ever get
  numerous the thing to check is that nothing selects the blob column
  it does not need.
- **Search is `LIKE '%term%'`** on a concatenation of four columns, so
  it cannot use an index. Fine at a few thousand rows per company;
  Postgres full-text would be the move if it stops being.
- **A composite `(org_id, status)` index** would help the default view.
  Not added, because at this size the planner is already fast enough and
  an unused index is a write cost for nothing.
- **Neon's cold start** dominates first-request latency on the deployed
  database; none of these numbers describe it.

---

## Summary

| | |
|---|---|
| Fixed | Ticket list paginated — 38× faster, 598× smaller at 50k |
| Fixed | `/stats` counts in SQL; linear growth became sublinear |
| Fixed | `Query.count()` tenancy leak, including the last-admin guard |
| Fixed | Per-process rate limiters |
| Next | Paginate the archive |
| Healthy | No N+1 queries; `org_id` indexed on every tenant table |
| Leave alone | Login latency — that cost is the security control |