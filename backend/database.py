"""Database engine, session factory, and lightweight migrations.

Works against both SQLite (local development) and PostgreSQL (deployment).
Which one you get is decided entirely by the DATABASE_URL environment
variable, so no code changes are needed to switch.
"""

import os
import re

from datetime import datetime, timezone
from sqlalchemy import event
from sqlalchemy import Integer, create_engine, inspect, text
from sqlalchemy.orm import (sessionmaker, DeclarativeBase, Mapped,
                            mapped_column, Session, with_loader_criteria)

# ── Connection URL ──────────────────────────────────────────────── #

DEFAULT_SQLITE_URL = "sqlite:///./tickets.db"


def normalize_db_url(url: str) -> str:
    """Make a hosted Postgres URL usable by SQLAlchemy 2.x + psycopg 3.

    Render, Neon, Supabase and Heroku hand out URLs beginning with
    `postgres://` or `postgresql://`. SQLAlchemy 2 maps the bare
    `postgresql://` prefix to psycopg2, which we don't install, and rejects
    `postgres://` outright. Rewriting the scheme to `postgresql+psycopg://`
    points it at psycopg 3.

    Query strings are preserved, which matters because Neon requires
    `?sslmode=require`.
    """
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if re.match(r"^postgresql://", url):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = normalize_db_url(os.environ.get("DATABASE_URL", DEFAULT_SQLITE_URL))
IS_SQLITE = DATABASE_URL.startswith("sqlite")


# ── Engine ──────────────────────────────────────────────────────── #

_engine_kwargs: dict = {}

if IS_SQLITE:
    # SQLite-only: allows the connection to be used across FastAPI's
    # threadpool. Passing this to Postgres raises a TypeError.
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    # Serverless Postgres (Neon, Supabase) suspends compute after a few
    # minutes of inactivity, which silently kills pooled connections.
    # Without pre_ping the next request fails with "server closed the
    # connection unexpectedly"; with it, SQLAlchemy tests the connection
    # and transparently reconnects.
    _engine_kwargs["pool_pre_ping"] = True
    _engine_kwargs["pool_recycle"] = 300      # seconds
    _engine_kwargs["pool_size"] = 5
    _engine_kwargs["max_overflow"] = 5

engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        # Nothing to reset: the company lives on the session, and each
        # request gets its own.


# ── Migrations ──────────────────────────────────────────────────── #
#
# SQLAlchemy's create_all() creates missing *tables* but never missing
# *columns*, so databases created before a column existed need a nudge.
#
# This used to use `PRAGMA table_info(...)`, which is SQLite-only syntax and
# fails on Postgres with `syntax error at or near "PRAGMA"` — at import time,
# before the app serves a single request. SQLAlchemy's inspector asks the same
# question in a way every dialect understands.

# column name -> SQL type used in ALTER TABLE
_TICKET_COLUMNS = {
    "ref":        "VARCHAR DEFAULT ''",
    "category":   "VARCHAR DEFAULT ''",
    "survey":     "JSON",
    "closed_at":  "VARCHAR DEFAULT ''",
    "deleted_at": "VARCHAR DEFAULT ''",
    "deleted_by": "VARCHAR DEFAULT ''",
}

# Indexes that ALTER TABLE ... ADD COLUMN does not create. Every archive and
# trash query filters on these two, so they matter once the table grows.
_INDEXES = [
    ("ix_tickets_ref",        "tickets", "ref"),
    ("ix_tickets_closed_at",  "tickets", "closed_at"),
    ("ix_tickets_deleted_at", "tickets", "deleted_at"),
]

# conversations predates direct messaging, when every thread was a requester
# talking to the helpdesk queue.
_CONVERSATION_COLUMNS = {
    "kind": "VARCHAR DEFAULT 'helpdesk'",
}

_USER_COLUMNS = {
    "email":          "VARCHAR DEFAULT ''",
    "created_at":     "VARCHAR DEFAULT ''",
    "failed_logins":  "INTEGER DEFAULT 0",
    "locked_until":   "VARCHAR DEFAULT ''",
    "requested_role": "VARCHAR DEFAULT ''",
    "email_verified_at": "VARCHAR DEFAULT ''",
    "verify_code_hash":  "VARCHAR DEFAULT ''",
    "verify_expires_at": "VARCHAR DEFAULT ''",
    "verify_attempts":   "INTEGER DEFAULT 0",
    "last_login":        "VARCHAR DEFAULT ''",
    "terms_version":     "VARCHAR DEFAULT ''",
    "terms_accepted_at": "VARCHAR DEFAULT ''",
    "tech_level":        "VARCHAR DEFAULT ''",
    # Existing accounts are marked as already onboarded by the data step in
    # migrate(): people mid-way through using the app should not be handed a
    # "welcome, here's how this works" tour.
    "onboarded_at":      "VARCHAR DEFAULT ''",
    # Platform ownership. A string rather than a boolean on purpose: there
    # is no boolean anywhere in this schema, and adding the first one would
    # mean the ALTER TABLE below needs a different default per dialect
    # (`DEFAULT 0` is a type error on Postgres, `DEFAULT FALSE` on older
    # SQLite). A timestamp costs nothing and records when access was given.
    "platform_owner_since": "VARCHAR DEFAULT ''",
    # Password reset. Separate from the verify_* columns on purpose — see
    # the comment on the model.
    "reset_code_hash":   "VARCHAR DEFAULT ''",
    "reset_expires_at":  "VARCHAR DEFAULT ''",
    "reset_attempts":    "INTEGER DEFAULT 0",
}

# The organizations table is not tenant scoped, so it is absent from
# _TENANT_TABLES and needs its own entry here.
_ORGANIZATION_COLUMNS = {
    "suspended_at":     "VARCHAR DEFAULT ''",
    "suspended_reason": "VARCHAR DEFAULT ''",
    # Approval. Empty means approved, which is what makes adding these to
    # a live database safe: every company that already exists keeps
    # working, and only registrations made after this deploy wait.
    "pending_since":    "VARCHAR DEFAULT ''",
    "rejected_at":      "VARCHAR DEFAULT ''",
    "rejected_reason":  "VARCHAR DEFAULT ''",
}

_ATTACHMENT_COLUMNS = {
    # Populated only when STORE_UPLOADS_IN_DB is on; see main.py.
    "data": "BYTEA" if not IS_SQLITE else "BLOB",
}


def _existing_columns(inspector, table: str) -> set:
    if not inspector.has_table(table):
        return set()
    return {col["name"] for col in inspector.get_columns(table)}


class TenantMixin:
    """Marks a table as belonging to a customer company.

    This is not just a convenient place to put the column. database.py
    registers a session-level filter against this mixin, so every SELECT
    touching any model that inherits it is automatically narrowed to the
    company in context — and raises if there is no company in context
    rather than quietly returning everybody's rows.

    The consequence worth knowing: you cannot read another company's data by
    forgetting a filter, because there is no filter to forget. Even
    session.get(Ticket, <another company's id>) returns None.
    """
    org_id: Mapped[int] = mapped_column(Integer, index=True, default=1)


# ══════════════════════ Company isolation ══════════════════════ #
#
# Every SELECT against a table that inherits TenantMixin is narrowed to one
# company automatically, by the listener below. This is deliberate: the
# alternative was adding a filter to 63 query sites and never forgetting one
# on any future query either, which is not a thing people are good at.
#
# Three properties worth stating plainly:
#
#   It fails CLOSED. A tenant query with no company in context raises
#   TenancyError rather than returning every company's rows. A bug therefore
#   shows up as a 500 in testing, not as a data leak in production.
#
#   It covers every access path, not just .filter(). session.get(Ticket, id)
#   for another company's ticket returns None, so ids cannot be walked.
#
#   Escaping it is explicit and greppable. Sign-in has to find a user before
#   it knows which company they are in, so it runs through cross_org(), and
#   every such place has to say why.

class TenancyError(RuntimeError):
    """A company-owned table was queried with no company on the session."""


def set_current_org(db, org_id) -> None:
    """Bind this session to a company.

    Deliberately on the Session and not in a ContextVar. FastAPI runs sync
    dependencies and sync endpoints in SEPARATE threadpool workers, and a
    context variable set inside one worker never reaches the other — the
    dependency would scope itself correctly while the endpoint it feeds ran
    unscoped. The session object, by contrast, is the same instance for the
    whole request, so whatever is bound here is what every query in that
    request sees.
    """
    db.info["org_id"] = org_id


class cross_org:
    """Deliberately read across companies. Say why in `reason`.

    Used by the demo reset and the startup backfill, which are about every
    company by definition. Anywhere else, think twice.
    """

    def __init__(self, db_or_reason, reason: str = ""):
        # Tolerates cross_org(db, "why") and cross_org("why") for the
        # session-less callers that wrap a whole block.
        if isinstance(db_or_reason, str):
            self.db, self.reason = None, db_or_reason
        else:
            self.db, self.reason = db_or_reason, reason
        if not self.reason:
            raise ValueError("cross_org() requires a reason")
        self._prev = None

    def __enter__(self):
        if self.db is not None:
            self._prev = self.db.info.get("cross_org")
            self.db.info["cross_org"] = True
        else:
            self._prev = _GLOBAL_CROSS_ORG[0]
            _GLOBAL_CROSS_ORG[0] = True
        return self

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.info["cross_org"] = self._prev
        else:
            _GLOBAL_CROSS_ORG[0] = self._prev
        return False


# Only for process-wide operations with no session in hand yet (startup
# backfill, the demo reset). A list so the flag is mutable from the class.
_GLOBAL_CROSS_ORG = [False]


def _install_tenant_filter() -> None:
    # TenantMixin lives in this module rather than in models.py precisely so
    # that this needs no import of models. It used to import it here, which
    # made the two modules circular: importing models first ran database,
    # which tried to import a models that was only half-built. It worked only
    # because main.py happened to import database first.

    @event.listens_for(Session, "do_orm_execute")
    def _scope_to_company(state):          # noqa: ANN001 - SQLAlchemy signature
        if not state.is_select:
            return
        if (_GLOBAL_CROSS_ORG[0]
                or state.session.info.get("cross_org")
                or state.execution_options.get("cross_org")):
            return

        # Queries against organizations, or anything else not company-owned,
        # pass straight through.
        if not any(issubclass(m.class_, TenantMixin) for m in state.all_mappers):
            return

        org_id = state.session.info.get("org_id")
        if org_id is None:
            raise TenancyError(
                "A company-owned table was queried with no company bound to "
                "the session. Either the request is missing authentication, "
                "or the access is deliberate and belongs inside "
                "cross_org(db, reason=...).")

        state.statement = state.statement.options(
            with_loader_criteria(TenantMixin,
                                 lambda cls: cls.org_id == org_id,
                                 include_aliases=True))


# Every table that belongs to a customer company. Existing rows default to
# org 1, the company created by _ensure_default_org below — on an upgrade
# there is exactly one tenant's worth of data and it all belongs to them.
_TENANT_TABLES = (
    "users", "tickets", "comments", "attachments", "conversations",
    "messages", "announcements", "invite_codes", "articles",
)

_ORG_COLUMN = {"org_id": "INTEGER DEFAULT 1"}


def _ensure_default_org() -> None:
    """Give a pre-multi-tenant database the company its data now belongs to.

    Runs before the unique index is swapped, because rows with a NULL org_id
    would make the composite index meaningless.
    """
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT id FROM organizations WHERE id = 1")).first()
        if not exists:
            # Only insert when there is data to adopt. A genuinely fresh
            # database gets its companies from the seeder instead.
            has_users = conn.execute(text("SELECT 1 FROM users LIMIT 1")).first()
            if has_users:
                conn.execute(text(
                    "INSERT INTO organizations (id, slug, name, plan, created_at) "
                    "VALUES (1, :slug, :name, 'starter', :now)"
                ), {"slug": "default", "name": "Default Company",
                    "now": datetime.now(timezone.utc).isoformat(timespec="seconds")})
                print("  migrated: adopted existing data into 'Default Company'")
        # Anything that slipped in without one.
        for table in _TENANT_TABLES:
            conn.execute(text(f"UPDATE {table} SET org_id = 1 WHERE org_id IS NULL"))

        # Accounts that pre-date the welcome tour have been using the app for
        # a while; don't greet them with an introduction to it.
        conn.execute(text(
            "UPDATE users SET onboarded_at = :now "
            "WHERE onboarded_at IS NULL OR onboarded_at = ''"
        ), {"now": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def _swap_user_unique_index() -> None:
    """Global unique username -> unique per company.

    The constraint lives in a named index rather than in the table
    definition, so this is a drop and a create on both SQLite and
    PostgreSQL — no table rebuild, no data copy.
    """
    inspector = inspect(engine)
    names = {ix["name"] for ix in inspector.get_indexes("users")}
    if "ix_users_org_name" in names and "ix_users_name" not in names:
        return
    with engine.begin() as conn:
        if "ix_users_name" in names:
            conn.execute(text("DROP INDEX ix_users_name"))
            print("  migrated: dropped the global unique index on users.name")
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_org_name "
            "ON users (org_id, name)"))
        # Lookups by name alone are gone, but name still gets searched
        # within a company, so keep a plain index on it.
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_users_name_plain ON users (name)"))
        print("  migrated: users are now unique per company")


_install_tenant_filter()


def migrate() -> None:
    """Add columns introduced after the first release, without dropping data.

    On a fresh database this is a no-op: create_all() has already made every
    table complete, so the inspector finds nothing missing.
    """
    inspector = inspect(engine)

    plan: list[tuple[str, str, str]] = []
    for table, columns in (
        ("tickets",       _TICKET_COLUMNS),
        ("conversations", _CONVERSATION_COLUMNS),
        ("users",       _USER_COLUMNS),
        ("organizations", _ORGANIZATION_COLUMNS),
        ("attachments", _ATTACHMENT_COLUMNS),
        *((t, _ORG_COLUMN) for t in _TENANT_TABLES),
    ):
        present = _existing_columns(inspector, table)
        if not present:
            continue  # table absent entirely; create_all() will handle it
        for name, sql_type in columns.items():
            if name not in present:
                plan.append((table, name, sql_type))

    if plan:
        with engine.begin() as conn:
            for table, name, sql_type in plan:
                conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {sql_type}'))
                print(f"  migrated: {table}.{name} added")

    # Order matters: back-fill org_id before the composite index is built
    # on it, or the index is created over nulls.
    _ensure_default_org()
    _swap_user_unique_index()

    # Create indexes separately. IF NOT EXISTS is supported by both SQLite
    # and PostgreSQL, so this is safe to run on every start.
    with engine.begin() as conn:
        for index_name, table, column in _INDEXES:
            if not inspect(engine).has_table(table):
                continue
            conn.execute(text(
                f"CREATE INDEX IF NOT EXISTS {index_name} ON {table} ({column})"
            ))


def describe_backend() -> str:
    """Human-readable summary for startup logs, with credentials stripped."""
    if IS_SQLITE:
        return f"SQLite ({DATABASE_URL})"
    safe = re.sub(r"://[^@]*@", "://***@", DATABASE_URL)
    return f"PostgreSQL ({safe})"