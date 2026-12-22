"""The platform console.

Two things are being protected here, and they are different.

The first is access: an account that is not a platform owner must not
reach these routes, and must not be able to tell that they exist. That is
a 404, not a 403, and the tests assert the 404 specifically — a 403 would
be a regression even though it also denies access.

The second is the boundary. The console is allowed to see counts and
company metadata and nothing else, and the strongest way to test that is
not to read the UI but to assert the exact field set of the response and
then grep the whole payload for Globex's deliberately distinctive seeded
text. If a ticket title ever reaches this endpoint, the second assertion
fails even if someone has added a field the first one now permits.

Destructive tests use a company created for the purpose rather than
Globex: the shared fixtures are session-scoped, so suspending or deleting
a seeded company would invalidate tokens other test modules are still
holding.
"""
import pytest

from conftest import GLOBEX, NORTHWIND, DEMO_PASSWORD

from database import SessionLocal, cross_org
from models import OrganizationDB, PlatformAuditDB, UserDB
from auth import utc_now_iso


CONSOLE_ROUTES = [
    "/platform/overview",
    "/platform/companies",
    "/platform/audit",
]

# Exactly what a company row may contain. Adding a field here should be a
# deliberate act with a reason, which is the point of pinning it.
COMPANY_FIELDS = {
    "id", "name", "slug", "plan", "created_at",
    "suspended_at", "suspended_reason",
    "pending_since", "rejected_at", "rejected_reason",
    "users_total", "admins", "technicians", "requesters",
    "tickets_total", "tickets_open", "tickets_in_progress", "tickets_closed",
    "last_activity",
}


def _set_owner(username, company_name, on=True):
    """Grant or revoke platform ownership directly, as manage.py does."""
    db = SessionLocal()
    try:
        with cross_org(db, "test: granting platform ownership"):
            org = db.query(OrganizationDB).filter(
                OrganizationDB.name == company_name).first()
            assert org is not None, f"no company named {company_name}"
            user = db.query(UserDB).filter(
                UserDB.name == username, UserDB.org_id == org.id).first()
            assert user is not None, f"no {username} in {company_name}"
            user.platform_owner_since = utc_now_iso() if on else ""
            db.commit()
    finally:
        db.close()


@pytest.fixture
def owner(client, auth):
    """Northwind's admin, temporarily running the platform.

    The grant happens before the token is minted, because the session
    payload reports ownership at sign-in. Revoked afterwards so no other
    module inherits an owner.
    """
    _set_owner("demo.admin", NORTHWIND, True)
    try:
        yield auth(NORTHWIND, "demo.admin")
    finally:
        _set_owner("demo.admin", NORTHWIND, False)


@pytest.fixture
def scratch(client):
    """A company that exists only for this test, created the normal way."""
    name = "Testco Holdings"
    r = client.post("/auth/register", json={
        "name": "testco.admin",
        "password": "testco12345",
        "email": "admin@testco.test",
        "company": name,
    })
    assert r.status_code == 201, r.text
    yield {"name": name, "slug": "testco-holdings", "username": "testco.admin",
           "password": "testco12345"}

    # Remove it however far the test got, so a failure does not leave a
    # company behind that later modules would count.
    db = SessionLocal()
    try:
        with cross_org(db, "test teardown: removing the scratch company"):
            org = db.query(OrganizationDB).filter(
                OrganizationDB.name == name).first()
            if org:
                for u in db.query(UserDB).filter(UserDB.org_id == org.id).all():
                    db.delete(u)
                db.delete(org)
                db.commit()
    finally:
        db.close()


# ── Access ──────────────────────────────────────────────────────── #

@pytest.mark.parametrize("route", CONSOLE_ROUTES)
def test_company_admin_cannot_reach_the_console(client, northwind, route):
    """A customer's admin is told the route does not exist."""
    r = client.get(route, headers=northwind)
    assert r.status_code == 404, (
        f"{route} answered {r.status_code} to a non-owner; it must answer "
        "404 so the console's existence is not advertised")


@pytest.mark.parametrize("route", CONSOLE_ROUTES)
def test_other_companys_admin_cannot_reach_the_console(client, globex, route):
    assert client.get(route, headers=globex).status_code == 404


def test_signed_out_is_rejected(client):
    for route in CONSOLE_ROUTES:
        assert client.get(route).status_code == 401


def test_owner_can_reach_the_console(client, owner):
    for route in CONSOLE_ROUTES:
        assert client.get(route, headers=owner).status_code == 200


def test_ownership_is_not_the_admin_role(client, auth):
    """Being an owner and being an admin are independent.

    A requester who is made an owner reaches the console; being made an
    owner gives them nothing inside their own company.
    """
    _set_owner("demo.user", NORTHWIND, True)
    try:
        headers = auth(NORTHWIND, "demo.user")
        assert client.get("/platform/companies", headers=headers).status_code == 200
        # Still only a requester at home. /invites is behind require_admin;
        # /users is not, which is why this asserts on the former.
        assert client.get("/invites", headers=headers).status_code == 403
    finally:
        _set_owner("demo.user", NORTHWIND, False)


def test_login_reports_ownership(client):
    r = client.post("/auth/login", data={
        "company": NORTHWIND, "username": "demo.admin",
        "password": DEMO_PASSWORD})
    assert r.json()["platform_owner"] is False

    _set_owner("demo.admin", NORTHWIND, True)
    try:
        r = client.post("/auth/login", data={
            "company": NORTHWIND, "username": "demo.admin",
            "password": DEMO_PASSWORD})
        assert r.json()["platform_owner"] is True
    finally:
        _set_owner("demo.admin", NORTHWIND, False)


# ── The boundary ────────────────────────────────────────────────── #

def test_company_payload_carries_only_metadata(client, owner):
    rows = client.get("/platform/companies", headers=owner).json()
    assert len(rows) >= 2
    for row in rows:
        assert set(row) == COMPANY_FIELDS, (
            "the console's company payload changed shape; if a field was "
            "added deliberately, add it to COMPANY_FIELDS and say why")


def test_console_never_returns_customer_content(client, owner):
    """Globex's seeded rows are marked; none of those marks may appear."""
    import json
    blob = json.dumps([client.get(r, headers=owner).json()
                       for r in CONSOLE_ROUTES])
    for marker in ("GLOBEX ONLY", "globex.example", "@demo.local"):
        assert marker.lower() not in blob.lower(), (
            f"{marker!r} reached the platform console — it is returning "
            "customer content, not metadata")


def test_overview_agrees_with_the_company_list(client, owner):
    overview = client.get("/platform/overview", headers=owner).json()
    rows = client.get("/platform/companies", headers=owner).json()
    assert overview["companies"] == len(rows)
    assert overview["users"] == sum(r["users_total"] for r in rows)
    assert overview["tickets"] == sum(r["tickets_total"] for r in rows)
    assert overview["tickets_open"] == sum(r["tickets_open"] for r in rows)


def test_role_counts_add_up(client, owner):
    for row in client.get("/platform/companies", headers=owner).json():
        assert row["admins"] + row["technicians"] + row["requesters"] \
            == row["users_total"]


# ── Suspension ──────────────────────────────────────────────────── #

def _org_id(client, owner, name):
    rows = client.get("/platform/companies", headers=owner).json()
    return next(r["id"] for r in rows if r["name"] == name)


def test_suspension_locks_a_company_out(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])

    # A token issued before the suspension must stop working too.
    before = client.post("/auth/login", data={
        "company": scratch["name"], "username": scratch["username"],
        "password": scratch["password"]})
    assert before.status_code == 200
    held = {"Authorization": f"Bearer {before.json()['access_token']}"}
    assert client.get("/tickets", headers=held).status_code == 200

    r = client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                    json={"reason": "unpaid invoice, 90 days overdue"})
    assert r.status_code == 200, r.text

    stale = client.get("/tickets", headers=held)
    assert stale.status_code == 403
    assert stale.json()["detail"]["code"] == "company_suspended"

    fresh = client.post("/auth/login", data={
        "company": scratch["name"], "username": scratch["username"],
        "password": scratch["password"]})
    assert fresh.status_code == 403
    assert fresh.json()["detail"]["code"] == "company_suspended"

    # And it does not spill: Northwind is unaffected.
    assert client.get("/platform/companies", headers=owner).status_code == 200

    r = client.post(f"/platform/companies/{oid}/reactivate", headers=owner,
                    json={"reason": "invoice settled this morning"})
    assert r.status_code == 200
    assert client.post("/auth/login", data={
        "company": scratch["name"], "username": scratch["username"],
        "password": scratch["password"]}).status_code == 200


def test_suspension_needs_a_real_reason(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    assert client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                       json={"reason": "nope"}).status_code == 422
    assert client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                       json={"reason": ""}).status_code == 422


def test_owner_cannot_suspend_their_own_company(client, owner):
    oid = _org_id(client, owner, NORTHWIND)
    r = client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                    json={"reason": "trying to lock myself out"})
    assert r.status_code == 400


def test_suspending_twice_is_rejected(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    assert client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                       json={"reason": "first suspension, legitimate"}
                       ).status_code == 200
    assert client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                       json={"reason": "second suspension, redundant"}
                       ).status_code == 409


# ── Plans ───────────────────────────────────────────────────────── #

def test_plan_change_is_recorded(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    r = client.patch(f"/platform/companies/{oid}/plan", headers=owner,
                     json={"plan": "enterprise",
                           "reason": "upgraded after the sales call"})
    assert r.status_code == 200
    assert r.json()["plan"] == "enterprise"

    entry = client.get("/platform/audit", headers=owner).json()[0]
    assert entry["action"] == "company.plan"
    assert entry["detail"] == "starter → enterprise"
    assert entry["reason"] == "upgraded after the sales call"


def test_unknown_plan_is_rejected(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    assert client.patch(f"/platform/companies/{oid}/plan", headers=owner,
                        json={"plan": "unlimited",
                              "reason": "inventing a plan tier"}
                        ).status_code == 422


# ── Deletion ────────────────────────────────────────────────────── #

def test_deletion_requires_the_slug_typed_exactly(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    r = client.request("DELETE", f"/platform/companies/{oid}", headers=owner,
                       json={"confirm_slug": "testco",
                             "reason": "wrong slug on purpose"})
    assert r.status_code == 400
    # Still there.
    assert any(c["id"] == oid for c in
               client.get("/platform/companies", headers=owner).json())


def test_deletion_removes_the_company_and_its_rows(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    r = client.request("DELETE", f"/platform/companies/{oid}", headers=owner,
                       json={"confirm_slug": scratch["slug"],
                             "reason": "test company, cleaning up"})
    assert r.status_code == 200, r.text
    assert r.json()["rows"].get("users") == 1

    assert not any(c["id"] == oid for c in
                   client.get("/platform/companies", headers=owner).json())
    # The account goes with it.
    assert client.post("/auth/login", data={
        "company": scratch["name"], "username": scratch["username"],
        "password": scratch["password"]}).status_code == 401


def test_owner_cannot_delete_their_own_company(client, owner):
    oid = _org_id(client, owner, NORTHWIND)
    r = client.request("DELETE", f"/platform/companies/{oid}", headers=owner,
                       json={"confirm_slug": "northwind",
                             "reason": "trying to delete my own company"})
    assert r.status_code == 400


# ── Audit ───────────────────────────────────────────────────────── #

def test_every_write_is_recorded_with_who_and_why(client, owner, scratch):
    oid = _org_id(client, owner, scratch["name"])
    before = len(client.get("/platform/audit", headers=owner).json())

    client.post(f"/platform/companies/{oid}/suspend", headers=owner,
                json={"reason": "auditing the audit trail"})
    client.post(f"/platform/companies/{oid}/reactivate", headers=owner,
                json={"reason": "putting it back again"})

    rows = client.get("/platform/audit", headers=owner).json()
    assert len(rows) == before + 2

    newest, previous = rows[0], rows[1]
    assert newest["action"] == "company.reactivate"
    assert previous["action"] == "company.suspend"
    for row in (newest, previous):
        assert row["actor"] == "demo.admin"
        assert row["org_name"] == scratch["name"]
        assert len(row["reason"]) >= 8
        assert row["at"]


def test_reads_are_not_audited(client, owner):
    """Only writes. A log of every page view buries the real entries."""
    before = len(client.get("/platform/audit", headers=owner).json())
    client.get("/platform/companies", headers=owner)
    client.get("/platform/overview", headers=owner)
    assert len(client.get("/platform/audit", headers=owner).json()) == before


def test_the_audit_table_is_not_tenant_scoped(client, owner):
    """It records actions that crossed companies; scoping it defeats it."""
    from database import TenantMixin
    assert not issubclass(PlatformAuditDB, TenantMixin)


# ── manage.py agrees with the API ───────────────────────────────── #

def test_cli_slug_matches_the_api(client):
    """manage.py copies org_slug rather than importing it. Keep them equal."""
    import main
    import manage
    for name in ("Acme Corp", "ACME  CORP", "Acme-Corp", NORTHWIND, GLOBEX,
                 "Ünïcode & Co.", "   padded   ", "a" * 80):
        assert manage._slug(name) == main.org_slug(name), name