#!/usr/bin/env python3
"""Fill a database with enough data to make the slow things visible.

The demo seed creates two companies and a few dozen tickets, which is
the right size for clicking around and useless for finding out what
breaks at scale. Nothing here is realistic prose — the point is row
counts, index behaviour and query shapes, not plausible ticket text.

    python bench/seed_bench.py --companies 200 --tickets 250

Writes through SQLAlchemy Core rather than the ORM, in batches. The ORM
would build 50,000 Python objects, run 50,000 INSERTs and spend most of
the time in the unit of work rather than the database — which both takes
minutes and measures the wrong thing.

SAFETY: refuses to touch a database that is not obviously a scratch one.
Pointing a seeder at production is a mistake you make exactly once, so
the name has to contain "bench" or "test", or --i-know-what-im-doing has
to be passed explicitly.
"""
import argparse
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import insert, text  # noqa: E402

import database  # noqa: E402
from database import Base, engine  # noqa: E402
from models import (  # noqa: E402
    CommentDB, OrganizationDB, TicketDB, UserDB,
)

STATUSES = ["Open", "In Progress", "Closed"]
# Weighted so the mix resembles a real queue: most work is done.
STATUS_WEIGHTS = [0.2, 0.15, 0.65]
PRIORITIES = ["Low", "Medium", "High"]
CATEGORIES = ["Hardware", "Software", "Network", "Account", "Other"]

# PBKDF2 costs ~100ms by design. Hashing 5,000 of them would take eight
# minutes and measure nothing but the hash, so every seeded account
# shares one precomputed digest. They are not meant to be signed in to;
# use the demo seed for that.
SHARED_HASH = ("pbkdf2_sha256$600000$benchmarkbenchmark$"
               "0000000000000000000000000000000000000000000000000000")

BATCH = 2_000


def iso(days_ago: float) -> str:
    return time.strftime(
        "%Y-%m-%dT%H:%M:%S+00:00",
        time.gmtime(time.time() - days_ago * 86400),
    )


def chunked(rows, size=BATCH):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def guard(url: str, override: bool) -> None:
    lowered = url.lower()
    if override or "bench" in lowered or "test" in lowered:
        return
    sys.exit(
        f"Refusing to seed {url!r}.\n"
        "The database name must contain 'bench' or 'test', or pass\n"
        "--i-know-what-im-doing. This script inserts tens of thousands\n"
        "of rows and is not something to run against real data."
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--companies", type=int, default=200)
    ap.add_argument("--users", type=int, default=25,
                    help="per company")
    ap.add_argument("--tickets", type=int, default=250,
                    help="per company")
    ap.add_argument("--comments", type=float, default=2.0,
                    help="average per ticket")
    ap.add_argument("--seed", type=int, default=1,
                    help="fixed by default, so two runs are comparable")
    ap.add_argument("--i-know-what-im-doing", action="store_true")
    args = ap.parse_args()

    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("Set DATABASE_URL first.")
    guard(url, args.i_know_what_im_doing)

    random.seed(args.seed)
    Base.metadata.create_all(bind=engine)
    database.migrate()

    print(f"  backend     {database.describe_backend()}")
    print(f"  companies   {args.companies:,}")
    print(f"  users       {args.companies * args.users:,}")
    print(f"  tickets     {args.companies * args.tickets:,}")
    print()

    started = time.perf_counter()

    # ── companies ──
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT COALESCE(MAX(id), 0) FROM organizations")).scalar()
        orgs = [{
            "id": existing + i + 1,
            "slug": f"bench-co-{existing + i + 1}",
            "name": f"Bench Company {existing + i + 1}",
            "plan": random.choice(["starter", "professional", "enterprise"]),
            "created_at": iso(random.uniform(30, 900)),
            "suspended_at": "", "suspended_reason": "",
            "pending_since": "", "rejected_at": "", "rejected_reason": "",
        } for i in range(args.companies)]
        for batch in chunked(orgs):
            conn.execute(insert(OrganizationDB), batch)
    print(f"  companies inserted  {time.perf_counter() - started:5.1f}s")

    org_ids = [o["id"] for o in orgs]

    # ── users ──
    t0 = time.perf_counter()
    names_by_org = {}
    users = []
    for oid in org_ids:
        names = []
        for u in range(args.users):
            # One admin, a few technicians, the rest requesters: the
            # shape that makes role-filtered queries behave realistically.
            role = ("Both" if u == 0
                    else "Technician" if u <= max(1, args.users // 6)
                    else "Requester")
            name = f"user{u}.co{oid}"
            names.append((name, role))
            users.append({
                "org_id": oid, "name": name,
                "email": f"{name}@bench.test", "role": role,
                "password_hash": SHARED_HASH,
                "created_at": iso(random.uniform(30, 900)),
                "requested_role": "", "failed_logins": 0,
                "locked_until": "", "email_verified_at": "",
                "verify_code_hash": "", "verify_expires_at": "",
                "verify_attempts": 0, "reset_code_hash": "",
                "reset_expires_at": "", "reset_attempts": 0,
                "last_login": "", "terms_version": "",
                "terms_accepted_at": "", "onboarded_at": "",
                "platform_owner_since": "", "tech_level": "",
            })
        names_by_org[oid] = names
    with engine.begin() as conn:
        for batch in chunked(users):
            conn.execute(insert(UserDB), batch)
    print(f"  users inserted      {time.perf_counter() - t0:5.1f}s")

    # ── tickets ──
    t0 = time.perf_counter()
    total_tickets = 0
    with engine.begin() as conn:
        first_ticket_id = conn.execute(
            text("SELECT COALESCE(MAX(id), 0) FROM tickets")).scalar() + 1
        next_id = first_ticket_id
        tickets = []
        for oid in org_ids:
            people = names_by_org[oid]
            requesters = [n for n, r in people if r == "Requester"] or [people[0][0]]
            techs = [n for n, r in people if r in ("Technician", "Both")]
            for t in range(args.tickets):
                status = random.choices(STATUSES, STATUS_WEIGHTS)[0]
                age = random.uniform(0, 720)
                assigned = random.random() < 0.8
                tickets.append({
                    "id": next_id, "org_id": oid,
                    "title": f"Bench ticket {next_id}",
                    "description": "Generated for benchmarking. " * 6,
                    "status": status,
                    "priority": random.choice(PRIORITIES),
                    "created_at": iso(age),
                    "updated_at": iso(max(0.0, age - random.uniform(0, 5))),
                    "requester": random.choice(requesters),
                    "technician": random.choice(techs) if assigned and techs else "",
                    "due_date": "", "category": random.choice(CATEGORIES),
                    "ref": f"BCH-{next_id:06d}",
                    "closed_at": iso(age - 1) if status == "Closed" else "",
                    "deleted_at": "", "deleted_by": "",
                    "history": [f"[{iso(age)}] Created by bench"],
                    "survey": {},
                })
                next_id += 1
            if len(tickets) >= BATCH * 5:
                for batch in chunked(tickets):
                    conn.execute(insert(TicketDB), batch)
                total_tickets += len(tickets)
                tickets = []
        if tickets:
            for batch in chunked(tickets):
                conn.execute(insert(TicketDB), batch)
            total_tickets += len(tickets)
    print(f"  tickets inserted    {time.perf_counter() - t0:5.1f}s")

    # ── comments ──
    t0 = time.perf_counter()
    last_ticket_id = first_ticket_id + total_tickets - 1
    with engine.begin() as conn:
        comments = []
        for tid in range(first_ticket_id, last_ticket_id + 1):
            for _ in range(random.randint(0, int(args.comments * 2))):
                comments.append({
                    "org_id": random.choice(org_ids) if False else None,
                    "ticket_id": tid,
                    "author": "bench", "author_role": "Technician",
                    "body": "Generated comment for benchmarking.",
                    "created_at": iso(random.uniform(0, 700)),
                })
            if len(comments) >= BATCH * 5:
                _flush_comments(conn, comments, first_ticket_id,
                                args.tickets, org_ids)
                comments = []
        if comments:
            _flush_comments(conn, comments, first_ticket_id,
                            args.tickets, org_ids)
    print(f"  comments inserted   {time.perf_counter() - t0:5.1f}s")

    resync_sequences()
    print(f"\n  total               {time.perf_counter() - started:5.1f}s")
    return 0


def resync_sequences() -> None:
    """Drag each identity sequence past the ids we inserted by hand.

    Postgres only advances a sequence when it ALLOCATES a value. Rows
    inserted with an explicit id leave it untouched, so the next
    ordinary insert asks for 1, finds it taken, and raises
    UniqueViolation on the primary key. The application looks broken
    and the seed looks fine, which is a miserable combination to debug.

    Worth knowing well beyond this script: the same trap catches any
    bulk import or restore that carries its own ids. SQLite has no
    sequence to fix — it derives the next rowid from the maximum — so
    this is a no-op there.
    """
    if database.IS_SQLITE:
        return
    with engine.begin() as conn:
        for table in ("organizations", "users", "tickets", "comments"):
            conn.execute(text(f"""
                SELECT setval(
                    pg_get_serial_sequence('{table}', 'id'),
                    COALESCE((SELECT MAX(id) FROM {table}), 1)
                )
            """))
    print("  sequences resynced")


def _flush_comments(conn, comments, first_ticket_id, per_company, org_ids):
    """A comment belongs to the same company as its ticket.

    Derived from the ticket id rather than carried around: tickets were
    allocated in contiguous runs of `per_company` per company, so the
    arithmetic is exact and saves holding a 50,000-entry map.
    """
    for c in comments:
        offset = (c["ticket_id"] - first_ticket_id) // per_company
        c["org_id"] = org_ids[min(offset, len(org_ids) - 1)]
    for batch in chunked(comments):
        conn.execute(insert(CommentDB), batch)


if __name__ == "__main__":
    raise SystemExit(main())