"""Sign-in: who gets in, who doesn't, and what the failures say."""
import uuid

from conftest import GLOBEX, NORTHWIND, DEMO_PASSWORD


def test_demo_accounts_can_sign_in(client):
    r = client.post("/auth/login", data={
        "company": NORTHWIND, "username": "demo.admin", "password": DEMO_PASSWORD,
    })
    assert r.status_code == 200
    assert r.json()["access_token"]
    assert r.json()["company"] == NORTHWIND


def test_company_name_is_matched_loosely(client):
    """A form that rejects a company's own name is a form nobody gets past.

    Case and spacing are the two things people get wrong when typing their
    employer's name, and neither should cost them a sign-in.
    """
    for typed in ("globex corporation", "GLOBEX CORPORATION", "  Globex Corporation  "):
        r = client.post("/auth/login", data={
            "company": typed, "username": "demo.admin", "password": DEMO_PASSWORD,
        })
        assert r.status_code == 200, f"{typed!r} should resolve to Globex"


def test_the_same_username_in_two_companies_is_two_accounts(client, northwind, globex):
    """Usernames are unique per company, not globally.

    This is the single assumption the whole tenancy design rests on, so it
    is worth asserting directly rather than inferring it from a leak test.
    """
    a = client.get("/auth/me", headers=northwind).json()
    b = client.get("/auth/me", headers=globex).json()
    assert a["name"] == b["name"] == "demo.admin"
    assert a["id"] != b["id"], "demo.admin in two companies must be two accounts"


def test_wrong_password_and_unknown_company_are_indistinguishable(client):
    """Same status and same message, so the form cannot be used to discover
    which companies have accounts here."""
    wrong_password = client.post("/auth/login", data={
        "company": NORTHWIND, "username": "demo.admin", "password": "not-the-password",
    })
    no_such_company = client.post("/auth/login", data={
        "company": "Acme Incorporated", "username": "demo.admin", "password": DEMO_PASSWORD,
    })
    no_such_user = client.post("/auth/login", data={
        "company": NORTHWIND, "username": "nobody.here", "password": DEMO_PASSWORD,
    })

    assert wrong_password.status_code == 401
    assert no_such_company.status_code == 401
    assert no_such_user.status_code == 401
    assert (wrong_password.json()["detail"]
            == no_such_company.json()["detail"]
            == no_such_user.json()["detail"])


def test_a_token_is_required(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_repeated_failures_lock_the_account(client, northwind):
    """Five wrong passwords and the account locks for fifteen minutes.

    Run against a throwaway account created for this test rather than a
    demo one: locking demo.user would strand every later test that signs
    in as them, and the lock cannot be cleared through the API.
    """
    name = f"lockout.{uuid.uuid4().hex[:8]}"
    created = client.post("/users", headers=northwind, json={
        "name": name, "email": f"{name}@northwind.example",
        "password": "correct-horse-battery", "role": "Requester",
    })
    assert created.status_code == 201, created.text

    # Works to begin with.
    ok = client.post("/auth/login", data={
        "company": NORTHWIND, "username": name, "password": "correct-horse-battery",
    })
    assert ok.status_code == 200

    for attempt in range(5):
        r = client.post("/auth/login", data={
            "company": NORTHWIND, "username": name, "password": "wrong",
        })
        assert r.status_code == 401, f"attempt {attempt + 1} should be a plain refusal"

    # Locked — and now even the RIGHT password is refused, which is the
    # whole point. A lockout that lets the real password through protects
    # nothing.
    locked = client.post("/auth/login", data={
        "company": NORTHWIND, "username": name, "password": "correct-horse-battery",
    })
    assert locked.status_code == 429
    assert "minute" in locked.json()["detail"].lower()