"""The Enterprise enquiry form.

The only unauthenticated write in the application, which is why it has a
honeypot and a rate limit, and why both are worth asserting rather than
assuming.
"""
import uuid

import pytest

from conftest import NORTHWIND

VENDOR_PASSWORD = "vendor-pw-12345"

import main


def enquiry(**overrides):
    body = {
        "full_name": "Dana Okonkwo",
        "work_email": f"dana.{uuid.uuid4().hex[:6]}@meridian-health.example",
        "job_title": "Head of IT Operations",
        "company": "Meridian Health",
        "company_size": "1001-5000",
        "seats": 40,
        "current_tool": "ServiceNow",
        "timeline": "This quarter",
        "country": "Ireland",
        "message": "Four hospitals on ServiceNow, looking at a Q1 migration.",
        "website": "",
    }
    body.update(overrides)
    return body


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    """The limiter is module-level and in memory, so it leaks between tests.

    Clearing it per test means each one starts from a known position
    instead of depending on how many enquiries the tests before it posted.
    """
    main._enquiry_attempts.clear()
    yield
    main._enquiry_attempts.clear()


@pytest.fixture
def vendor(client, auth):
    """An account that runs the platform, which is who enquiries belong to.

    A dedicated account rather than demo.admin, for two reasons. The
    test below needs an admin of organisation 1 who is NOT an owner, and
    demo.admin cannot be both at once. And giving the flag to a plain
    Requester demonstrates the thing the new rule is built on: running
    the platform and administering a company are orthogonal, so the
    inbox must consult the flag and never the role.
    """
    from database import SessionLocal, cross_org
    from models import OrganizationDB, UserDB
    from auth import hash_password, utc_now_iso

    db = SessionLocal()
    try:
        with cross_org(db, "test: creating a platform owner"):
            org = db.query(OrganizationDB).filter(
                OrganizationDB.name == NORTHWIND).first()
            user = UserDB(
                org_id=org.id,
                name="vendor.owner",
                email="owner@techhelp.test",
                role="Requester",
                password_hash=hash_password(VENDOR_PASSWORD),
                created_at=utc_now_iso(),
                platform_owner_since=utc_now_iso(),
                terms_version=main.TERMS_VERSION,
                terms_accepted_at=utc_now_iso(),
            )
            db.add(user)
            db.commit()
            user_id = user.id
    finally:
        db.close()

    try:
        yield auth(NORTHWIND, "vendor.owner", VENDOR_PASSWORD)
    finally:
        db = SessionLocal()
        try:
            with cross_org(db, "test teardown"):
                doomed = db.query(UserDB).filter(UserDB.id == user_id).first()
                if doomed:
                    db.delete(doomed)
                    db.commit()
        finally:
            db.close()


def _count(client, vendor):
    return len(client.get("/sales-enquiries", headers=vendor).json())


def test_anyone_can_submit_without_signing_in(client, vendor):
    before = _count(client, vendor)
    r = client.post("/sales-enquiries", json=enquiry())
    assert r.status_code == 201, r.text
    assert _count(client, vendor) == before + 1


def test_the_honeypot_is_accepted_and_discarded(client, vendor):
    """Answer 201, store nothing.

    Rejecting it would tell whoever wrote the bot which field to leave
    alone next time, so the response is indistinguishable from success.
    """
    before = _count(client, vendor)
    r = client.post("/sales-enquiries", json=enquiry(website="http://spam.example"))
    assert r.status_code == 201
    assert _count(client, vendor) == before, "honeypot submissions must not be stored"


@pytest.mark.parametrize("field,value", [
    ("work_email", "not-an-email"),
    ("full_name", "x"),
    ("company_size", "enormous"),
    ("timeline", "whenever"),
    ("current_tool", "carrier pigeon"),
    ("seats", 0),
    ("message", "hi"),
])
def test_bad_input_is_refused_field_by_field(client, field, value):
    r = client.post("/sales-enquiries", json=enquiry(**{field: value}))
    assert r.status_code == 422, f"{field}={value!r} should not be accepted"
    assert any(field in str(err.get("loc", "")) for err in r.json()["detail"]), (
        f"the error should name {field}: {r.text[:200]}"
    )


def test_a_flood_from_one_client_is_throttled(client):
    for i in range(main.MAX_ENQUIRIES_PER_WINDOW):
        r = client.post("/sales-enquiries", json=enquiry())
        assert r.status_code == 201, f"submission {i + 1} should be allowed"

    blocked = client.post("/sales-enquiries", json=enquiry())
    assert blocked.status_code == 429
    assert "hour" in blocked.json()["detail"].lower()


def test_only_the_platform_owner_can_read_them(
        client, vendor, northwind, globex, nw_tech):
    """An enquiry belongs to whoever runs Tech Help, not to a customer.

    The rule is the platform_owner_since flag and nothing else. The
    `northwind` assertion below is the one that matters: that account is
    an admin of the founding organisation, which used to be the whole
    test, and it must now be refused like any other customer.
    """
    client.post("/sales-enquiries", json=enquiry())

    assert client.get("/sales-enquiries", headers=vendor).status_code == 200

    # An admin of organisation 1 who is not an owner: the old rule let
    # this account in.
    assert client.get("/sales-enquiries", headers=northwind).status_code == 403
    assert client.get("/sales-enquiries", headers=globex).status_code == 403
    assert client.get("/sales-enquiries", headers=nw_tech).status_code == 403
    assert client.get("/sales-enquiries").status_code == 401


def test_the_count_says_whether_you_are_allowed(client, vendor, globex, northwind):
    """`allowed` exists so the admin page can decide whether to show the tab.

    A bare zero would make a customer admin with no access and a platform
    admin with an empty inbox look identical.
    """
    assert client.get("/sales-enquiries/count", headers=vendor).json()["allowed"] is True
    body = client.get("/sales-enquiries/count", headers=globex).json()
    assert body["allowed"] is False
    assert body["outstanding"] == 0


def test_marking_one_handled_records_who_and_when(client, vendor, globex):
    client.post("/sales-enquiries", json=enquiry())
    newest = client.get("/sales-enquiries", headers=vendor).json()[0]
    assert newest["handled_at"] == ""

    assert client.patch(f"/sales-enquiries/{newest['id']}",
                        headers=globex, json={"handled": True}).status_code == 403

    r = client.patch(f"/sales-enquiries/{newest['id']}",
                     headers=vendor, json={"handled": True})
    assert r.status_code == 200

    updated = next(e for e in client.get("/sales-enquiries", headers=vendor).json()
                   if e["id"] == newest["id"])
    assert updated["handled_at"], "handled is a timestamp, not a flag"
    assert updated["handled_by"] == "vendor.owner"


def test_enquiries_are_not_tenant_scoped(client, vendor):
    """The one table besides organizations that sits outside the tenancy
    filter, because the person filling in the form has no company yet.

    Asserted here so that if somebody later adds TenantMixin to it for
    consistency, this fails rather than the enquiries quietly vanishing.
    """
    from models import SalesEnquiryDB
    from database import TenantMixin

    assert not issubclass(SalesEnquiryDB, TenantMixin)
    assert not hasattr(SalesEnquiryDB, "org_id")