#!/usr/bin/env python3
"""Time every read endpoint and count the SQL each one emits.

Two numbers per endpoint, and the second is the one that matters.

Latency tells you how it feels today, on this machine, at this data
size. Query COUNT tells you how it will behave at ten times the data,
because a constant number of queries stays constant while a count that
rises with the number of rows is an N+1 and will keep getting worse.
An endpoint at 40ms issuing 300 queries is in far more trouble than one
at 90ms issuing four.

Runs in-process through TestClient, so there is no network, no uvicorn
and no JSON serialisation over a socket in the measurement — just the
application and the database.

    DATABASE_URL=postgresql://... python bench/profile_queries.py
"""
import argparse
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, text  # noqa: E402

import database  # noqa: E402
import main  # noqa: E402
from auth import create_access_token, hash_password, utc_now_iso  # noqa: E402
from database import SessionLocal, cross_org, engine  # noqa: E402
from models import OrganizationDB, UserDB  # noqa: E402


class Counter:
    """Counts statements against the engine for the current block."""

    def __init__(self):
        self.n = 0
        self.statements = []

    def __enter__(self):
        self.n = 0
        self.statements = []
        event.listen(engine, "before_cursor_execute", self._hit)
        return self

    def __exit__(self, *exc):
        event.remove(engine, "before_cursor_execute", self._hit)

    def _hit(self, conn, cursor, statement, params, context, many):
        self.n += 1
        if len(self.statements) < 400:
            self.statements.append(" ".join(statement.split())[:110])


def ensure_actor(org_name_fragment="Bench Company"):
    """A real account to measure as, plus an owner for the console.

    The seeded accounts share one fake password digest and cannot sign
    in; that is deliberate, since hashing five thousand passwords would
    cost eight minutes and measure PBKDF2. Two real accounts are enough.
    """
    db = SessionLocal()
    try:
        with cross_org(db, "benchmark setup"):
            org = (db.query(OrganizationDB)
                     .filter(OrganizationDB.name.like(f"{org_name_fragment}%"))
                     .order_by(OrganizationDB.id)
                     .offset(100)      # somewhere in the middle, not row one
                     .first())
            if org is None:
                sys.exit("No benchmark data. Run bench/seed_bench.py first.")

            actor = db.query(UserDB).filter(
                UserDB.org_id == org.id, UserDB.name == "bench.actor").first()
            if actor is None:
                actor = UserDB(
                    org_id=org.id, name="bench.actor",
                    email="actor@bench.test", role="Both",
                    password_hash=hash_password("bench-password-1"),
                    created_at=utc_now_iso(),
                    platform_owner_since=utc_now_iso(),
                    terms_version=main.TERMS_VERSION,
                    terms_accepted_at=utc_now_iso(),
                )
                db.add(actor)
                db.commit()
            return org.name, actor.name, org.id
    finally:
        db.close()


def measure(client, headers, method, path, body=None, runs=12):
    # One untimed call first: the first request to any endpoint pays for
    # connection setup and whatever the query planner has not cached, and
    # that is not what anyone is trying to find out here.
    client.request(method, path, headers=headers, json=body)

    timings, counts = [], []
    sample = []
    for _ in range(runs):
        with Counter() as c:
            t0 = time.perf_counter()
            r = client.request(method, path, headers=headers, json=body)
            timings.append((time.perf_counter() - t0) * 1000)
        counts.append(c.n)
        if not sample:
            sample = c.statements
    return {
        "status": r.status_code,
        "p50": statistics.median(timings),
        "p95": sorted(timings)[int(len(timings) * 0.95) - 1],
        "queries": statistics.median(counts),
        "bytes": len(r.content),
        "sample": sample,
    }


def main_() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--show-sql", metavar="PATH",
                    help="print the statements one endpoint emits")
    args = ap.parse_args()

    if not os.environ.get("DATABASE_URL"):
        sys.exit("Set DATABASE_URL first.")

    org_name, actor, org_id = ensure_actor()
    token = create_access_token({"sub": actor, "org": org_id})
    headers = {"Authorization": f"Bearer {token}"}

    with engine.connect() as conn:
        rows = {
            t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            for t in ("organizations", "users", "tickets", "comments")
        }

    print(f"  {database.describe_backend()}")
    print("  " + "   ".join(f"{k} {v:,}" for k, v in rows.items()))
    print(f"  measuring as {actor} in {org_name}\n")

    endpoints = [
        ("GET", "/tickets", None),
        ("GET", "/tickets?status=Open", None),
        ("GET", "/tickets?search=ticket+4", None),
        ("GET", "/tickets/archive", None),
        ("GET", "/tickets/trash", None),
        ("GET", "/stats", None),
        ("GET", "/users", None),
        ("GET", "/users/pending", None),
        ("GET", "/announcements", None),
        ("GET", "/articles", None),
        ("GET", "/chat/conversations", None),
        ("GET", "/chat/poll", None),
        ("GET", "/invites", None),
        ("GET", "/platform/overview", None),
        ("GET", "/platform/companies", None),
        ("GET", "/platform/pending", None),
        ("GET", "/platform/audit", None),
        ("POST", "/tickets", {"title": "Benchmark write",
                              "description": "x", "priority": "Low",
                              "requester": "bench.actor"}),
    ]

    client = TestClient(main.app)

    if args.show_sql:
        hit = next(e for e in endpoints if e[1] == args.show_sql)
        r = measure(client, headers, hit[0], hit[1], hit[2], runs=1)
        print(f"  {hit[1]} emitted {r['queries']} statements:\n")
        for i, s in enumerate(r["sample"], 1):
            print(f"   {i:3d}  {s}")
        return 0

    print(f"  {'endpoint':<34}{'code':>5}{'p50 ms':>9}{'p95 ms':>9}"
          f"{'queries':>9}{'kB':>8}")
    print("  " + "-" * 74)

    flagged = []
    for method, path, body in endpoints:
        r = measure(client, headers, method, path, body, runs=args.runs)
        label = f"{method} {path}"
        print(f"  {label:<34}{r['status']:>5}{r['p50']:>9.1f}{r['p95']:>9.1f}"
              f"{r['queries']:>9}{r['bytes'] / 1024:>8.1f}")
        # A handful of queries is a shape; dozens is a loop.
        if r["queries"] >= 10:
            flagged.append((label, r["queries"]))

    if flagged:
        print("\n  Endpoints issuing 10 or more queries — likely N+1:")
        for label, n in flagged:
            print(f"    {label}  ({n} queries)")
        print("\n  Inspect one with:  --show-sql '<path>'")
    else:
        print("\n  No endpoint issued 10 or more queries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_())