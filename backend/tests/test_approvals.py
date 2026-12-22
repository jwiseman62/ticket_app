"""The gate on new company registrations.

A company registered from outside waits for the platform owner before
anyone in it can sign in. Three things are worth pinning:

  * the gate exists and holds, including against a token issued before
    a decision was made;
  * it does not apply to companies that already existed, because the
    column means "pending" rather than "approved" and an empty value is
    therefore the safe answer on an existing database;
  * demo mode bypasses it, because a public demo whose sign-up ends at
    "awaiting approval" is a locked door with a welcome mat.

The test suite runs with DEMO_MODE on, so most of the tests here have
to turn it off deliberately — which is itself the clearest statement of
what the flag does.
"""
import pytest

from conftest import NORTHWIND

from auth import hash_password, utc_now_iso
from database import SessionLocal, cross_org
from models import OrganizationDB, UserDB

import main


OWNER_PASSWORD = "gatekeeper-pw-1"
APPLICANT_PASSWORD = "applicant-pw-1"


@pytest.fixture
def gated(monkeypatch):
    """Registration as it behaves in production: the gate is on."""
    monkeypatch.setattr(main, "DEMO_MODE", False)


@pytest.fixture
def owner(client, auth):
    """Somebody who can work the queue."""
    db = SessionLocal()
    try:
        with cross_org(db, "test: creating a platform owner"):
            org = db.query(OrganizationDB).filter(
                OrganizationDB.name == NORTHWIND).first()
            user = UserDB(
                org_id=org.id, name="gate.owner",
                email="gate@techhelp.test", role="Requester",
                password_hash=hash_password(OWNER_PASSWORD),
                created_at=utc_now_iso(),
                platform_owner_since=utc_now_iso(),
                terms_version=main.TERMS_VERSION,
                terms_accepted_at=utc_now_iso(),
            )
            db.add(user); db.commit()
            uid = user.id
    finally:
        db.close()

    try:
        yield auth(NORTHWIND, "gate.owner", OWNER_PASSWORD)
    finally:
        db = SessionLocal()
        try:
            with cross_org(db, "test teardown"):
                doomed = db.query(UserDB).filter(UserDB.id == uid).first()
                if doomed:
                    db.delete(doomed); db.commit()
        finally:
            db.close()


def _apply(client, company, username="founder"):
    r = client.post("/auth/register", json={
        "name": username, "password": APPLICANT_PASSWORD,
        "email": f"{username}@{username}.test", "company": company,
    })
    assert r.status_code == 201, r.text
    return r.json()


def _signin(client, company, username="founder"):
    return client.post("/auth/login", data={
        "company": company, "username": username,
        "password": APPLICANT_PASSWORD})


def _cleanup(*names):
    db = SessionLocal()
    try:
        with cross_org(db, "test teardown"):
            for name in names:
                org = db.query(OrganizationDB).filter(
                    OrganizationDB.name == name).first()
                if not org:
                    continue
                for u in db.query(UserDB).filter(
                        UserDB.org_id == org.id).all():
                    db.delete(u)
                db.delete(org)
            db.commit()
    finally:
        db.close()


@pytest.fixture
def applicant(client, gated):
    name = "Gatehouse Testing Ltd"
    body = _apply(client, name)
    yield {"company": name, "body": body}
    _cleanup(name)


# ── The gate ────────────────────────────────────────────────────── #

def test_a_new_company_is_told_it_is_waiting(applicant):
    assert applicant["body"]["founded_company"] is True
    assert applicant["body"]["awaiting_approval"] is True


def test_nobody_in_it_can_sign_in_yet(client, applicant):
    r = _signin(client, applicant["company"])
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "company_pending"


def test_approving_lets_them_in(client, owner, applicant):
    pending = client.get("/platform/pending", headers=owner).json()
    row = next(c for c in pending if c["name"] == applicant["company"])

    r = client.post(f"/platform/companies/{row['id']}/approve",
                    headers=owner, json={"note": "checked them out"})
    assert r.status_code == 200, r.text
    assert _signin(client, applicant["company"]).status_code == 200


def test_rejecting_keeps_them_out_and_says_so(client, owner, applicant):
    pending = client.get("/platform/pending", headers=owner).json()
    row = next(c for c in pending if c["name"] == applicant["company"])

    assert client.post(f"/platform/companies/{row['id']}/reject",
                       headers=owner,
                       json={"reason": "no"}).status_code == 422

    r = client.post(f"/platform/companies/{row['id']}/reject", headers=owner,
                    json={"reason": "disposable domain, no website"})
    assert r.status_code == 200

    out = _signin(client, applicant["company"])
    assert out.status_code == 403
    assert out.json()["detail"]["code"] == "company_rejected"


def test_the_reason_is_never_shown_to_the_applicant(client, owner, applicant):
    """It is a note between the vendor and itself."""
    pending = client.get("/platform/pending", headers=owner).json()
    row = next(c for c in pending if c["name"] == applicant["company"])
    secret = "founder is a known timewaster"
    client.post(f"/platform/companies/{row['id']}/reject", headers=owner,
                json={"reason": secret})

    assert secret not in _signin(client, applicant["company"]).text


def test_a_decision_cannot_be_made_twice(client, owner, applicant):
    pending = client.get("/platform/pending", headers=owner).json()
    row = next(c for c in pending if c["name"] == applicant["company"])

    assert client.post(f"/platform/companies/{row['id']}/approve",
                       headers=owner, json={}).status_code == 200
    assert client.post(f"/platform/companies/{row['id']}/approve",
                       headers=owner, json={}).status_code == 409
    assert client.post(f"/platform/companies/{row['id']}/reject",
                       headers=owner,
                       json={"reason": "changed my mind entirely"}
                       ).status_code == 409


# ── Who may work the queue ──────────────────────────────────────── #

def test_the_queue_is_invisible_to_customers(client, northwind, globex):
    for headers in (northwind, globex):
        assert client.get("/platform/pending",
                          headers=headers).status_code == 404


def test_customers_cannot_approve_anybody(client, northwind, applicant):
    assert client.post("/platform/companies/1/approve", headers=northwind,
                       json={}).status_code == 404


# ── What the owner is shown ─────────────────────────────────────── #

PENDING_FIELDS = {"id", "name", "slug", "plan", "created_at",
                  "pending_since", "founder", "founder_email"}


def test_the_queue_carries_registration_details_and_nothing_else(
        client, owner, applicant):
    row = next(c for c in client.get("/platform/pending",
                                     headers=owner).json()
               if c["name"] == applicant["company"])

    assert set(row) == PENDING_FIELDS, (
        "the approval queue's shape changed; it is meant to carry "
        "registration data only")
    # Enough to decide with.
    assert row["founder"] == "founder"
    assert row["founder_email"] == "founder@founder.test"


def test_the_queue_is_oldest_first(client, owner, gated):
    _apply(client, "Queue One", "one")
    _apply(client, "Queue Two", "two")
    try:
        names = [c["name"] for c in client.get("/platform/pending",
                                               headers=owner).json()]
        assert names.index("Queue One") < names.index("Queue Two")
    finally:
        _cleanup("Queue One", "Queue Two")


# ── What the gate does NOT do ───────────────────────────────────── #

def test_existing_companies_are_unaffected(client, northwind, globex):
    """The column means "pending", so an empty value is approved.

    Written the other way round, every company on the deployed database
    would have become pending on the next deploy. This is the test that
    would have caught that.
    """
    assert client.get("/tickets", headers=northwind).status_code == 200
    assert client.get("/tickets", headers=globex).status_code == 200


def test_joining_an_existing_company_needs_no_approval(client, gated, owner):
    """The gate is on new companies, not on people.

    Whoever joins an existing company is that company admin's business.
    """
    before = len(client.get("/platform/pending", headers=owner).json())
    r = client.post("/auth/register", json={
        "name": "newjoiner", "password": APPLICANT_PASSWORD,
        "email": "newjoiner@northwind.test", "company": NORTHWIND,
    })
    assert r.status_code == 201
    assert r.json()["founded_company"] is False
    assert r.json()["awaiting_approval"] is False
    assert len(client.get("/platform/pending",
                          headers=owner).json()) == before

    db = SessionLocal()
    try:
        with cross_org(db, "test teardown"):
            u = db.query(UserDB).filter(UserDB.name == "newjoiner").first()
            if u:
                db.delete(u); db.commit()
    finally:
        db.close()


def test_demo_mode_skips_the_queue(client, owner):
    """No `gated` fixture here: the suite runs with DEMO_MODE on.

    A visitor to the public demo must be able to register and use it in
    one sitting, with nobody in the loop.
    """
    name = "Demo Walkup Co"
    try:
        body = _apply(client, name, "walkup")
        assert body["awaiting_approval"] is False
        assert _signin(client, name, "walkup").status_code == 200
        assert not any(c["name"] == name for c in
                       client.get("/platform/pending", headers=owner).json())
    finally:
        _cleanup(name)


# ── The record ──────────────────────────────────────────────────── #

def test_decisions_are_audited(client, owner, applicant):
    before = len(client.get("/platform/audit", headers=owner).json())
    pending = client.get("/platform/pending", headers=owner).json()
    row = next(c for c in pending if c["name"] == applicant["company"])

    client.post(f"/platform/companies/{row['id']}/approve", headers=owner,
                json={"note": "spoke to them on the phone"})

    entries = client.get("/platform/audit", headers=owner).json()
    assert len(entries) == before + 1
    newest = entries[0]
    assert newest["action"] == "company.approve"
    assert newest["actor"] == "gate.owner"
    assert newest["org_name"] == applicant["company"]
    assert newest["reason"] == "spoke to them on the phone"