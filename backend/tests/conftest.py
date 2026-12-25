"""Shared fixtures for the backend suite.

Two things have to happen before anything from the application is
imported, and both are easy to get wrong:

  1. DATABASE_URL must point at a throwaway file. database.py reads it at
     import time to build the engine, so setting it afterwards is too late
     and the tests would run against whatever tickets.db happens to be
     lying in the working directory — or, if DATABASE_URL is exported in
     the shell, against the real database.

  2. The backend package has to be importable. The suite lives in
     backend/tests/, and the modules it tests are one directory up.

So the environment is set and sys.path is extended at the top of this
file, before the application imports further down. The import order here
is load bearing; please don't tidy it.
"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# A new database file per run, in the system temp directory rather than
# the repo, so a failed run never leaves a stale db next to the source and
# a parallel run never collides.
_DB_FILE = Path(tempfile.mkdtemp(prefix="techhelp-tests-")) / "test.db"

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_FILE}"
os.environ["DEMO_MODE"] = "true"
os.environ.setdefault("SECRET_KEY", "test-secret-not-used-anywhere-real")
# Keep the suite offline and quiet: no outbound email, no provider key.
os.environ.pop("RESEND_API_KEY", None)

import pytest                                    # noqa: E402
from fastapi.testclient import TestClient        # noqa: E402

import main                                      # noqa: E402
import seed_demo                                 # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402

# The two companies seed_demo creates. Globex rows are titled
# "GLOBEX ONLY — ..." so a leak into Northwind is visible rather than
# merely absent.
NORTHWIND = "Northwind Traders"
GLOBEX = "Globex Corporation"
DEMO_PASSWORD = "demo1234"


@pytest.fixture(scope="session", autouse=True)
def _database():
    """Create the schema once and seed both demo companies."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo.seed(db)
    finally:
        db.close()
    yield
    engine.dispose()


@pytest.fixture(scope="session")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(scope="session")
def token(client):
    """Sign in and return a bearer token. Fails loudly, not silently."""
    def _token(company, username, password=DEMO_PASSWORD):
        r = client.post(
            "/auth/login",
            data={"company": company, "username": username, "password": password},
        )
        assert r.status_code == 200, (
            f"login failed for {username}@{company}: "
            f"{r.status_code} {r.text[:200]}"
        )
        return r.json()["access_token"]
    return _token


@pytest.fixture(scope="session")
def auth(token):
    """Authorization headers for a demo account."""
    def _auth(company, username, password=DEMO_PASSWORD):
        return {"Authorization": f"Bearer {token(company, username, password)}"}
    return _auth


@pytest.fixture(scope="session")
def northwind(auth):
    return auth(NORTHWIND, "demo.admin")


@pytest.fixture(scope="session")
def globex(auth):
    return auth(GLOBEX, "demo.admin")


@pytest.fixture(scope="session")
def nw_user(auth):
    return auth(NORTHWIND, "demo.user")


@pytest.fixture(scope="session")
def nw_tech(auth):
    return auth(NORTHWIND, "demo.tech")

@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Throttle counters live in a table now, not in a module dict.

    They are shared state either way, so they still have to be cleared
    between tests — otherwise a test's result depends on how many
    requests the tests before it happened to make. Autouse and in
    conftest, so no test file has to remember.
    """
    from database import SessionLocal
    from sqlalchemy import text

    def clear():
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM rate_limits"))
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()

    clear()
    yield
    clear()