"""Account recovery, and the tenancy bug that preceded it.

The interesting cases here are all consequences of one fact: usernames
are unique per company, not globally. Two companies can both have a
`jsmith`, so every recovery endpoint has to be told which company before
it reads the users table — and because the listener in database.py fails
closed, forgetting is not a subtle bug but a 500 on every call. That is
precisely what had happened to /auth/verify and /auth/resend-code, and
the first tests below pin it shut.

Email is captured rather than sent. The code only exists in the message
body, which is the point — there is no endpoint that will hand it over —
so the tests read it the same way a person would.
"""
import re

import pytest

from conftest import GLOBEX, NORTHWIND

import main


CODE = re.compile(r"\b(\d{6})\b")


@pytest.fixture
def mail(monkeypatch):
    """Turn email on and capture whatever would have been sent.

    main imports both names directly, so these are patched on main
    rather than on email_utils.
    """
    outbox = []

    def capture(subject, body, to=None):
        outbox.append({"subject": subject, "body": body,
                       "to": list(to or [])})

    monkeypatch.setattr(main, "email_configured", lambda: True)
    monkeypatch.setattr(main, "send_notification", capture)
    # The throttle is module state and would otherwise leak between
    # tests in whatever order they happen to run.
    main._recovery_attempts.clear()
    yield outbox
    main._recovery_attempts.clear()


@pytest.fixture
def no_mail(monkeypatch):
    monkeypatch.setattr(main, "email_configured", lambda: False)
    main._recovery_attempts.clear()
    yield
    main._recovery_attempts.clear()


def _register(client, company, username, email):
    r = client.post("/auth/register", json={
        "name": username, "password": "original-pw-1", "email": email,
        "company": company,
    })
    assert r.status_code == 201, r.text
    return {"company": company, "username": username, "email": email}


@pytest.fixture
def twins(client):
    """The same username in two different companies.

    Not demo accounts: those are excluded from recovery on purpose, so
    they cannot be used to test it.
    """
    a = _register(client, "Recovery Alpha", "jsmith", "jsmith@alpha.test")
    b = _register(client, "Recovery Beta", "jsmith", "jsmith@beta.test")
    yield a, b

    from database import SessionLocal, cross_org
    from models import OrganizationDB, UserDB
    db = SessionLocal()
    try:
        with cross_org(db, "test teardown"):
            for name in ("Recovery Alpha", "Recovery Beta"):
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


def code_from(outbox):
    assert outbox, "nothing was emailed"
    found = CODE.search(outbox[-1]["body"])
    assert found, f"no six-digit code in: {outbox[-1]['body']!r}"
    return found.group(1)


# ── The tenancy fix ─────────────────────────────────────────────── #

def test_verify_does_not_explode_without_a_company(client):
    """It used to raise TenancyError and return 500 to every caller."""
    r = client.post("/auth/verify", json={
        "company": NORTHWIND, "username": "demo.admin", "code": "123456"})
    assert r.status_code == 400, r.text
    assert "500" not in str(r.status_code)


def test_verify_requires_the_company_field(client):
    """Omitting it is a validation error, not a server error."""
    r = client.post("/auth/verify",
                    json={"username": "demo.admin", "code": "123456"})
    assert r.status_code == 422


def test_resend_code_is_quiet_and_does_not_explode(client):
    for company in (NORTHWIND, GLOBEX, "No Such Company"):
        r = client.post("/auth/resend-code",
                        json={"company": company, "username": "demo.admin"})
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True


# ── What the sign-in page is allowed to ask ─────────────────────── #

def test_recovery_options_reports_email_availability(client, mail):
    assert client.get("/auth/recovery").json() == {"email": True}


def test_recovery_options_when_mail_is_off(client, no_mail):
    assert client.get("/auth/recovery").json() == {"email": False}


def test_without_email_the_answer_is_honest(client, no_mail):
    """503 and an instruction, rather than a form that does nothing."""
    r = client.post("/auth/forgot-password",
                    json={"company": NORTHWIND, "username": "someone"})
    assert r.status_code == 503
    assert "administrator" in r.json()["detail"]

    r = client.post("/auth/forgot-username", json={"email": "a@b.test"})
    assert r.status_code == 503


# ── Enumeration ─────────────────────────────────────────────────── #

def test_unknown_account_and_real_account_answer_identically(
        client, mail, twins):
    real, _ = twins
    a = client.post("/auth/forgot-password", json={
        "company": real["company"], "username": real["username"]})
    b = client.post("/auth/forgot-password", json={
        "company": real["company"], "username": "nobody.at.all"})
    c = client.post("/auth/forgot-password", json={
        "company": "No Such Company", "username": "nobody.at.all"})

    assert a.status_code == b.status_code == c.status_code == 200
    assert a.json() == b.json() == c.json()


def test_forgot_username_answers_identically_for_unknown_addresses(
        client, mail):
    a = client.post("/auth/forgot-username",
                    json={"email": "nobody@nowhere.test"})
    b = client.post("/auth/forgot-username", json={"email": "not-an-email"})
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()
    assert not mail


# ── Demo accounts ───────────────────────────────────────────────── #

def test_demo_accounts_cannot_be_reset(client, mail):
    """Resetting demo.admin would take the public demo down for everyone."""
    r = client.post("/auth/forgot-password",
                    json={"company": NORTHWIND, "username": "demo.admin"})
    assert r.status_code == 200
    assert not mail, "a reset code was issued for a demo account"


def test_demo_accounts_are_absent_from_username_lookup(client, mail):
    from database import SessionLocal, cross_org
    from models import UserDB
    db = SessionLocal()
    try:
        with cross_org(db, "test: find a demo address"):
            demo = db.query(UserDB).filter(
                UserDB.name == "demo.admin").first()
            address = str(demo.email or "") if demo else ""
    finally:
        db.close()

    if not address:
        pytest.skip("the demo seed has no email on demo.admin")

    client.post("/auth/forgot-username", json={"email": address})
    assert not mail


# ── The two companies ───────────────────────────────────────────── #

def test_a_code_is_only_valid_in_its_own_company(client, mail, twins):
    alpha, beta = twins

    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    alpha_code = code_from(mail)

    # The same code, offered against the other company's jsmith.
    r = client.post("/auth/reset-password", json={
        "company": beta["company"], "username": "jsmith",
        "code": alpha_code, "new_password": "intruder-pw-1"})
    assert r.status_code == 400, r.text

    # And Beta's account is untouched.
    assert client.post("/auth/login", data={
        "company": beta["company"], "username": "jsmith",
        "password": "original-pw-1"}).status_code == 200


def test_the_code_goes_to_the_right_mailbox(client, mail, twins):
    alpha, _ = twins
    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    assert mail[-1]["to"] == [alpha["email"]]


# ── The happy path ──────────────────────────────────────────────── #

def test_a_password_can_actually_be_reset(client, mail, twins):
    alpha, _ = twins

    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    code = code_from(mail)

    r = client.post("/auth/reset-password", json={
        "company": alpha["company"], "username": "jsmith",
        "code": code, "new_password": "brand-new-pw-9"})
    assert r.status_code == 200, r.text

    assert client.post("/auth/login", data={
        "company": alpha["company"], "username": "jsmith",
        "password": "brand-new-pw-9"}).status_code == 200
    assert client.post("/auth/login", data={
        "company": alpha["company"], "username": "jsmith",
        "password": "original-pw-1"}).status_code == 401


def test_a_code_cannot_be_used_twice(client, mail, twins):
    alpha, _ = twins
    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    code = code_from(mail)

    body = {"company": alpha["company"], "username": "jsmith",
            "code": code, "new_password": "first-change-1"}
    assert client.post("/auth/reset-password", json=body).status_code == 200

    body["new_password"] = "second-change-2"
    assert client.post("/auth/reset-password", json=body).status_code == 400


def test_a_short_password_is_refused(client, mail, twins):
    alpha, _ = twins
    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    code = code_from(mail)
    r = client.post("/auth/reset-password", json={
        "company": alpha["company"], "username": "jsmith",
        "code": code, "new_password": "short"})
    assert r.status_code == 422


# ── Guessing ────────────────────────────────────────────────────── #

def test_wrong_codes_are_limited_and_then_the_code_is_burned(
        client, mail, twins):
    alpha, _ = twins
    client.post("/auth/forgot-password", json={
        "company": alpha["company"], "username": "jsmith"})
    real = code_from(mail)

    wrong = "000000" if real != "000000" else "111111"
    body = {"company": alpha["company"], "username": "jsmith",
            "code": wrong, "new_password": "guessed-it-123"}

    for _ in range(main.RESET_MAX_ATTEMPTS):
        assert client.post("/auth/reset-password", json=body).status_code == 400

    assert client.post("/auth/reset-password",
                       json=body).status_code == 429

    # Burned: even the real code no longer works.
    body["code"] = real
    assert client.post("/auth/reset-password", json=body).status_code == 400


def test_requests_are_throttled(client, mail, twins):
    alpha, _ = twins
    body = {"company": alpha["company"], "username": "jsmith"}
    for _ in range(main.RECOVERY_MAX_PER_WINDOW):
        assert client.post("/auth/forgot-password",
                           json=body).status_code == 200
    assert client.post("/auth/forgot-password", json=body).status_code == 429


# ── Forgot username ─────────────────────────────────────────────── #

def test_username_lookup_emails_the_accounts_with_their_companies(
        client, mail, twins):
    """One address, one company here — but the company must be named,
    because the username alone is not enough to sign in."""
    alpha, _ = twins
    r = client.post("/auth/forgot-username", json={"email": alpha["email"]})
    assert r.status_code == 200

    body = mail[-1]["body"]
    assert "jsmith" in body
    assert alpha["company"] in body
    assert mail[-1]["to"] == [alpha["email"]]


def test_username_lookup_spans_companies_for_one_address(client, mail):
    """The whole reason this endpoint reads across companies."""
    shared = "shared.person@example.test"
    _register(client, "Recovery Gamma", "gperson", shared)
    _register(client, "Recovery Delta", "dperson", shared)
    try:
        client.post("/auth/forgot-username", json={"email": shared})
        body = mail[-1]["body"]
        assert "gperson" in body and "Recovery Gamma" in body
        assert "dperson" in body and "Recovery Delta" in body
    finally:
        from database import SessionLocal, cross_org
        from models import OrganizationDB, UserDB
        db = SessionLocal()
        try:
            with cross_org(db, "test teardown"):
                for name in ("Recovery Gamma", "Recovery Delta"):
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


def test_username_lookup_returns_nothing_in_the_body(client, mail, twins):
    """The list goes to the mailbox, never to the caller."""
    alpha, _ = twins
    r = client.post("/auth/forgot-username", json={"email": alpha["email"]})
    assert "jsmith" not in r.text
    assert alpha["company"] not in r.text