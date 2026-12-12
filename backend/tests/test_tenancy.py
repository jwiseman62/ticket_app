"""Cross-tenant isolation.

This replaces the standalone test_tenancy.py script, which printed results
rather than asserting them and carried absolute sandbox paths, so it could
only ever run on one machine.

The design under test: every company-owned table inherits TenantMixin, and
a session-level listener narrows each SELECT to one company. It fails
closed — a company-owned query with no company bound raises rather than
returning everyone's rows.

Globex's seeded rows are titled "GLOBEX ONLY — ..." precisely so that a
leak shows up as the wrong words on the page rather than as a count that
happens to be too high.
"""
import re

import pytest

from conftest import GLOBEX, NORTHWIND, DEMO_PASSWORD

GLOBEX_MARKER = re.compile(r"GLOBEX ONLY|globex\.example", re.I)

# Routes that are deliberately not company-scoped, or that mutate.
NOT_TENANT_SCOPED = {
    "/health",
    "/plans",
    "/terms/status",
    "/sales-enquiries",         # the vendor's, not any customer's
    "/sales-enquiries/count",
}


def _get_paths(app):
    return sorted({
        r.path for r in app.routes
        if hasattr(r, "methods") and "GET" in r.methods and "{" not in r.path
    })


def test_no_get_route_leaks_the_other_company(client, northwind):
    """Walk every parameterless GET as Northwind and look for Globex.

    A sweep rather than a list, so a route added next year is covered
    without anyone remembering to add it here.
    """
    import main

    leaked = []
    checked = 0
    for path in _get_paths(main.app):
        if path in NOT_TENANT_SCOPED:
            continue
        r = client.get(path, headers=northwind)
        if r.status_code >= 400:
            continue            # refused is fine; leaking is not
        checked += 1
        if GLOBEX_MARKER.search(r.text):
            leaked.append(path)

    assert checked > 5, "the sweep found almost nothing to check — has routing changed?"
    assert leaked == [], f"Globex data visible to Northwind on: {leaked}"


def test_a_ticket_id_from_another_company_is_not_found(client, northwind, globex):
    """Guessing an id must not work.

    The filter applies to the lookup itself, so another company's ticket is
    not 'forbidden' — it does not exist. 404 and 403 are both acceptable;
    200 is the bug.
    """
    globex_tickets = client.get("/tickets", headers=globex).json()
    assert globex_tickets, "Globex should have seeded tickets to try to steal"
    victim = globex_tickets[0]["id"]

    r = client.get(f"/tickets/{victim}", headers=northwind)
    assert r.status_code in (403, 404), (
        f"Northwind read Globex ticket {victim}: {r.status_code} {r.text[:200]}"
    )


@pytest.mark.parametrize("method,suffix", [
    ("GET", ""),
    ("PUT", ""),
    ("DELETE", ""),
    ("GET", "/comments"),
    ("POST", "/comments"),
    ("GET", "/attachments"),
])
def test_id_addressed_operations_are_scoped(client, northwind, globex, method, suffix):
    """Reading is not the only way to reach a row.

    An update or a delete that finds the row before checking the company
    would be just as much of a leak, and a quieter one.
    """
    victim = client.get("/tickets", headers=globex).json()[0]["id"]
    url = f"/tickets/{victim}{suffix}"

    body = {"body": "probe"} if suffix == "/comments" else {"status": "Closed"}
    r = client.request(method, url, headers=northwind, json=body)

    assert r.status_code != 200, (
        f"{method} {url} succeeded across companies: {r.text[:200]}"
    )
    assert r.status_code in (400, 403, 404, 405, 422), (
        f"{method} {url} gave an unexpected {r.status_code}: {r.text[:200]}"
    )


def test_a_token_cannot_be_pointed_at_another_company(client):
    """The company comes from the token, not from the request.

    Signing in to Globex and then asking for Northwind's data has to fail
    even though the credentials are perfectly valid — for the other
    company.
    """
    r = client.post("/auth/login", data={
        "company": GLOBEX, "username": "demo.admin", "password": DEMO_PASSWORD,
    })
    globex_token = r.json()["access_token"]

    tickets = client.get(
        "/tickets",
        headers={"Authorization": f"Bearer {globex_token}"},
    ).json()

    assert tickets, "Globex should see its own tickets"
    assert all(GLOBEX_MARKER.search(t["title"]) for t in tickets), (
        "a Globex token returned something that is not Globex's"
    )


def test_the_filter_fails_closed(client):
    """No company bound means an exception, not everyone's rows.

    This is the property that makes the whole design trustworthy: a future
    endpoint that forgets authentication crashes loudly instead of quietly
    serving every customer's tickets to whoever asked.
    """
    from database import SessionLocal, TenancyError
    from models import TicketDB

    db = SessionLocal()
    try:
        with pytest.raises(TenancyError):
            db.query(TicketDB).all()
    finally:
        db.close()


def test_crossing_deliberately_is_possible_and_must_say_why(client):
    """The escape hatch exists, and it demands a reason.

    Platform-level work genuinely needs to see every company. Requiring a
    reason string means each crossing is self-documenting at the call site
    rather than being an unexplained bypass.
    """
    from database import SessionLocal, cross_org
    from models import TicketDB

    db = SessionLocal()
    try:
        with cross_org(db, "test: confirming the hatch opens"):
            everything = db.query(TicketDB).all()
        assert len(everything) > 0

        with pytest.raises((TypeError, ValueError)):
            with cross_org(db):          # no reason given
                pass
    finally:
        db.close()