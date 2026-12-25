#!/usr/bin/env python3
"""Throughput and latency under concurrent clients.

Unlike profile_queries.py, this one goes over HTTP against a running
uvicorn, so it includes the bits that only show up with real
concurrency: the connection pool, the GIL, JSON serialisation onto a
socket, and whatever uvicorn itself costs.

    # terminal 1
    DATABASE_URL=postgresql://... uvicorn main:app --port 8000

    # terminal 2
    DATABASE_URL=postgresql://... python bench/load.py --clients 32

Read the OUTPUT with its machine in mind. Requests per second depends
on how many cores the host has and what else is running; the numbers
are only comparable against other runs on the same box. What travels
between machines is the SHAPE: which endpoints collapse first, whether
latency rises smoothly or falls off a cliff, and how close throughput
gets to the theoretical ceiling for the work being done.
"""
import argparse
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from auth import create_access_token  # noqa: E402
from database import SessionLocal, cross_org  # noqa: E402
from models import OrganizationDB, UserDB  # noqa: E402


def actor_token():
    db = SessionLocal()
    try:
        with cross_org(db, "benchmark setup"):
            user = db.query(UserDB).filter(
                UserDB.name == "bench.actor").first()
            if user is None:
                sys.exit("Run bench/profile_queries.py once first — it "
                         "creates the account this measures as.")
            org = db.query(OrganizationDB).filter(
                OrganizationDB.id == user.org_id).first()
            return create_access_token({"sub": user.name, "org": org.id})
    finally:
        db.close()


def run(base, headers, method, path, body, clients, seconds):
    """Hammer one endpoint for a fixed wall time."""
    deadline = time.perf_counter() + seconds
    latencies, errors = [], 0

    def worker():
        nonlocal errors
        mine = []
        # One client per thread: sharing one across threads serialises
        # on its internal pool and measures httpx rather than the app.
        with httpx.Client(base_url=base, timeout=30.0) as c:
            while time.perf_counter() < deadline:
                t0 = time.perf_counter()
                try:
                    r = c.request(method, path, headers=headers, json=body)
                    if r.status_code >= 400:
                        errors += 1
                except Exception:
                    errors += 1
                mine.append((time.perf_counter() - t0) * 1000)
        return mine

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=clients) as pool:
        for chunk in pool.map(lambda _: worker(), range(clients)):
            latencies.extend(chunk)
    elapsed = time.perf_counter() - started

    if not latencies:
        return None
    ordered = sorted(latencies)
    return {
        "rps": len(latencies) / elapsed,
        "p50": statistics.median(ordered),
        "p95": ordered[int(len(ordered) * 0.95) - 1],
        "p99": ordered[int(len(ordered) * 0.99) - 1],
        "max": ordered[-1],
        "n": len(latencies),
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--clients", type=int, default=16)
    ap.add_argument("--seconds", type=float, default=5.0)
    args = ap.parse_args()

    try:
        httpx.get(f"{args.base}/health", timeout=5.0)
    except Exception:
        sys.exit(f"Nothing answering at {args.base}. Start uvicorn first.")

    headers = {"Authorization": f"Bearer {actor_token()}"}

    cases = [
        ("GET", "/health", None, False),
        ("GET", "/tickets", None, True),
        ("GET", "/stats", None, True),
        ("GET", "/users", None, True),
        ("GET", "/platform/companies", None, True),
        # Sign-in is deliberately expensive: PBKDF2 is tuned to cost
        # about 100ms of CPU so that a stolen database is not a list of
        # passwords. That makes it the one endpoint whose ceiling is set
        # by arithmetic rather than by the database, and it is worth
        # seeing that in the numbers rather than being surprised by it.
        ("POST", "/auth/login", "form", False),
    ]

    print(f"  {args.clients} concurrent clients, {args.seconds:g}s each\n")
    print(f"  {'endpoint':<28}{'req/s':>9}{'p50':>8}{'p95':>8}{'p99':>8}"
          f"{'max':>8}{'errors':>8}")
    print("  " + "-" * 77)

    for method, path, body, authed in cases:
        h = dict(headers) if authed else {}
        payload = None
        if body == "form":
            # Login takes a form, not JSON; measured separately below.
            r = run_form(args, path)
        else:
            r = run(args.base, h, method, path, payload,
                    args.clients, args.seconds)
        if not r:
            continue
        print(f"  {method + ' ' + path:<28}{r['rps']:>9.0f}{r['p50']:>8.1f}"
              f"{r['p95']:>8.1f}{r['p99']:>8.1f}{r['max']:>8.0f}"
              f"{r['errors']:>8}")

    print("\n  req/s is specific to this machine. Compare runs, not boxes.")
    return 0


def run_form(args, path):
    """Login, which posts a form and is expected to be slow."""
    deadline = time.perf_counter() + args.seconds
    latencies, errors = [], 0
    data = {"company": "Bench Company 101", "username": "bench.actor",
            "password": "bench-password-1"}

    def worker():
        nonlocal errors
        mine = []
        with httpx.Client(base_url=args.base, timeout=30.0) as c:
            while time.perf_counter() < deadline:
                t0 = time.perf_counter()
                try:
                    r = c.post(path, data=data)
                    if r.status_code >= 400:
                        errors += 1
                except Exception:
                    errors += 1
                mine.append((time.perf_counter() - t0) * 1000)
        return mine

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.clients) as pool:
        for chunk in pool.map(lambda _: worker(), range(args.clients)):
            latencies.extend(chunk)
    elapsed = time.perf_counter() - started
    if not latencies:
        return None
    ordered = sorted(latencies)
    return {
        "rps": len(latencies) / elapsed,
        "p50": statistics.median(ordered),
        "p95": ordered[int(len(ordered) * 0.95) - 1],
        "p99": ordered[int(len(ordered) * 0.99) - 1],
        "max": ordered[-1], "n": len(latencies), "errors": errors,
    }


if __name__ == "__main__":
    raise SystemExit(main())