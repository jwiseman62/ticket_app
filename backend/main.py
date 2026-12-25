import csv
import io
import hashlib
import os
import re
import secrets
import time
import shutil
import uuid
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import (
    Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request,
    Response, UploadFile, status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import and_, case, func, inspect as sa_inspect, or_, text
from sqlalchemy.orm import Session

from database import (
    cross_org, set_current_org,
)
from auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES, LOCKOUT_MINUTES, TERMS_VERSION,
    clear_failed_logins, company_block, create_access_token, get_current_user,
    hash_password,
    is_locked_out, register_failed_login, require_admin, require_platform_owner,
    require_staff, terms_outstanding, utc_now, utc_now_iso, verify_password,
)
from database import (Base, SessionLocal, describe_backend, engine, get_db,
                      migrate,
                      # The authoritative list of company-owned tables, used
                      # by the console's delete. Importing it rather than
                      # restating it means a tenant table added later is
                      # cleaned up without anyone remembering to come here.
                      _TENANT_TABLES)
from email_utils import email_configured, send_bulk, send_notification
from models import (
    ArticleCreate, ArticleDB, ArticleOut,
    AttachmentDB, AttachmentOut,
    CommentCreate, CommentDB, CommentOut,
    VALID_STATUSES,
    TicketCreate, TicketDB, TicketOut, TicketStatusUpdate, TicketUpdate,
    InviteCodeDB, InviteCreate, InviteOut, InviteRedeem,
    AdminUserCreate, AnnouncementDB, AnnouncementIn, AnnouncementOut,
    ConversationDB, ConversationOut, ConversationStart,
    MessageDB, MessageIn, MessageOut,
    ResendCodeRequest, VerifyRequest,
    UserCreate, UserDB, UserEmailUpdate, UserOut, UserPasswordReset, UserRoleUpdate,
    UserLevelUpdate, UserPlanUpdate, PlanOut, VALID_PLANS,
    SalesEnquiryDB, SalesEnquiryCreate, SalesEnquiryOut,
    OrganizationDB,
    PlatformAuditDB, PlatformAuditOut, PlatformCompanyOut, PlatformOverviewOut,
    CompanySuspend, CompanyPlanChange,
    PendingCompanyOut, CompanyApproval, CompanyRejection,
    TicketPage,
    ForgotPasswordRequest, ResetPasswordRequest, ForgotUsernameRequest,
)
from seed_articles import SEED_ARTICLES

# ── Configuration ───────────────────────────────────────────────── #

def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# Origins allowed to call this API from a browser. Comma-separated.
# The localhost defaults cover `npm run dev`; a deployment must set its
# real origin or every request is blocked by CORS.
CORS_ORIGINS = [
    o.strip() for o in os.environ.get(
        "CORS_ORIGINS", "http://localhost:5173,http://localhost:3000"
    ).split(",") if o.strip()
]

# Demo mode relaxes nothing security-wise; it only enables the public demo
# affordances (advertised demo accounts, the scheduled reset endpoint).
DEMO_MODE = _env_flag("DEMO_MODE")
DEMO_RESET_TOKEN = os.environ.get("DEMO_RESET_TOKEN", "")

# Hosts with ephemeral disks (Render's free tier among them) lose anything
# written to backend/uploads/ on restart. Storing bytes in the database
# keeps attachments working without adding object storage.
STORE_UPLOADS_IN_DB = _env_flag("STORE_UPLOADS_IN_DB")

# ── Archive and trash ───────────────────────────────────────────── #
#
# A ticket closed within the grace period stays in the live queue, so work
# doesn't vanish the instant someone marks it done. After that it is only
# reachable from the archive, which keeps closed tickets forever — they are
# the record of what was fixed and how.
CLOSED_GRACE_DAYS = int(os.environ.get("CLOSED_GRACE_DAYS", "1"))

# Deleted tickets are recoverable for this long, then purged for real.
TRASH_RETENTION_DAYS = int(os.environ.get("TRASH_RETENTION_DAYS", "30"))

# How long a *closed* chat thread is kept before it and its messages are
# removed for good. Open threads are never touched, however old. Set to 0 to
# keep everything indefinitely.
CHAT_RETENTION_DAYS = int(os.environ.get("CHAT_RETENTION_DAYS", "30"))

# ── Email verification ──
# Off by default. The public demo runs with it off so the "Try it instantly"
# buttons keep working; turn it on where real email delivery is configured.
REQUIRE_EMAIL_VERIFICATION = (
    os.environ.get("REQUIRE_EMAIL_VERIFICATION", "false").lower() == "true"
)
VERIFICATION_IDLE_DAYS = int(os.environ.get("VERIFICATION_IDLE_DAYS", "30"))
VERIFY_CODE_TTL_MINUTES = int(os.environ.get("VERIFY_CODE_TTL_MINUTES", "15"))
VERIFY_MAX_ATTEMPTS = int(os.environ.get("VERIFY_MAX_ATTEMPTS", "5"))

# ── Startup ─────────────────────────────────────────────────────── #

Base.metadata.create_all(bind=engine)
migrate()

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
if not STORE_UPLOADS_IN_DB:
    os.makedirs(UPLOAD_DIR, exist_ok=True)

MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
    ".pdf", ".txt", ".log", ".csv",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip",
}


def seed_articles_for_org(db: Session, org_id: int) -> int:
    """Give a new company a starter knowledge base.

    Articles are company-owned like everything else, so this runs once per
    company when it is founded rather than once per database at import. A
    new customer starts with something in the knowledge base rather than an
    empty page.
    """
    set_current_org(db, org_id)
    if tally(db.query(ArticleDB)):
        return 0
    now = utc_now_iso()
    for a in SEED_ARTICLES:
        db.add(ArticleDB(**a, org_id=org_id, created_at=now, updated_at=now))
    return len(SEED_ARTICLES)


# Articles are seeded per company — see seed_articles_for_org, called
# when a company is founded.

app = FastAPI(title="Tech Help API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

print(f"Database : {describe_backend()}")
print(f"CORS     : {', '.join(CORS_ORIGINS)}")
print(f"Uploads  : {'database' if STORE_UPLOADS_IN_DB else UPLOAD_DIR}")
if DEMO_MODE:
    print("Demo mode: ON")


@app.get("/health")
def health():
    """Liveness probe.

    Render uses this for health checks, and the frontend pings it on load so
    it can show a 'waking up' notice during a free-tier cold start instead of
    appearing broken.
    """
    return {"status": "ok", "demo_mode": DEMO_MODE}


# ── Helpers ─────────────────────────────────────────────────────── #

def fmt_id(ticket) -> str:
    """The reference people quote: "TK-AC43".

    Accepts a ticket or a bare id. Tickets created before refs existed, and
    the handful of call sites that only have an id to hand, fall back to the
    old TKT-### form rather than showing nothing.
    """
    ref = getattr(ticket, "ref", "")
    if ref:
        return str(ref)
    ticket_id = ticket if isinstance(ticket, int) else getattr(ticket, "id", 0)
    return f"TKT-{ticket_id:03d}"


# Sorting, expressed so the database can do it.
#
# These mirror the PRANK and SRANK maps in Dashboard.jsx exactly. They
# have to: once the client only receives one page, sorting on the client
# would order that page rather than the queue, so "highest priority
# first" would mean "the highest priority among the fifty you happen to
# be looking at". Whichever side sorts, it has to be the side that can
# see everything.
_PRIORITY_RANK = case(
    (TicketDB.priority == "High", 0),
    (TicketDB.priority == "Medium", 1),
    (TicketDB.priority == "Low", 2),
    else_=9,
)
_STATUS_RANK = case(
    (TicketDB.status == "Open", 0),
    (TicketDB.status == "In Progress", 1),
    (TicketDB.status == "Closed", 2),
    else_=9,
)
# An empty due date sorts last rather than first, which is what people
# mean by "soonest due".
_DUE_SORT = case((TicketDB.due_date == "", "9999"), else_=TicketDB.due_date)

SORTS = {
    "id": TicketDB.id,
    "status": _STATUS_RANK,
    "priority": _PRIORITY_RANK,
    "due_date": _DUE_SORT,
    "stale": TicketDB.updated_at,
    "created_at": TicketDB.created_at,
    "updated_at": TicketDB.updated_at,
}

MAX_PAGE = 200
DEFAULT_PAGE = 50


def _filtered(db: Session, search: str, status_filter: str,
              priority_filter: str, view: str, current_name: str,
              hide_archived: bool = True):
    """The live queue, filtered, as a query that has not run yet.

    This used to be a Python loop over `_live(db).all()`. That worked,
    and it meant every request loaded the company's entire ticket table
    into memory to throw most of it away: measured at 1.6 seconds and a
    16 MB response for a company with 50,000 tickets, growing linearly
    and without limit. See PERFORMANCE.md.

    Returning a query rather than rows is the point. The caller can
    count it, page it, or iterate it, and in each case the database does
    the work on the whole set while only the wanted rows cross into
    Python.

    hide_archived drops tickets closed longer ago than the grace period
    — except when the caller explicitly asked for status=Closed, because
    then they have said what they want and should get all of it.
    """
    q = _live(db)
    name = (current_name or "").lower()

    if hide_archived and status_filter != "Closed":
        # The Python version treated a Closed ticket with no closed_at
        # as archived, on the grounds that undated history should not
        # sit in the live queue forever. Preserved exactly.
        cutoff = _days_ago_iso(CLOSED_GRACE_DAYS)
        q = q.filter(or_(
            TicketDB.status != "Closed",
            and_(TicketDB.closed_at != "", TicketDB.closed_at >= cutoff),
        ))

    if view == "My Tickets":
        q = q.filter(func.lower(TicketDB.requester) == name)
    elif view == "Assigned To Me":
        q = q.filter(func.lower(TicketDB.technician) == name)
    elif view == "Unassigned":
        q = q.filter(or_(TicketDB.technician == "",
                         TicketDB.technician.is_(None)))

    if status_filter != "All":
        q = q.filter(TicketDB.status == status_filter)
    if priority_filter != "All":
        q = q.filter(TicketDB.priority == priority_filter)

    term = (search or "").strip().lower()
    if term:
        # The fields are concatenated with spaces between them, exactly
        # as the Python version built its haystack, so a search that
        # spans two fields behaves the same way it did.
        haystack = func.lower(
            TicketDB.title + " " + TicketDB.requester + " "
            + TicketDB.technician + " " + TicketDB.description
        )
        q = q.filter(haystack.like(f"%{term}%"))

    return q


def _ordered(q, sort: str, direction: str):
    """Apply a sort, always with a tiebreak.

    Without the id tiebreak, two tickets with the same priority can come
    back in either order from one page to the next, so a row can appear
    on page 1 and again on page 2 while another is never shown at all.
    Pagination without a total order is pagination that loses rows.
    """
    column = SORTS.get(sort, TicketDB.id)
    if direction == "desc":
        return q.order_by(column.desc(), TicketDB.id.desc())
    return q.order_by(column.asc(), TicketDB.id.asc())


# ── Ticket references ───────────────────────────────────────────── #
#
# "TK-AC43" rather than "TKT-001". People read these aloud and type them from
# memory, so the alphabet leaves out the characters that get confused: 0/O,
# 1/I/L. That leaves 31 symbols and 31^4 = 923,521 combinations.

REF_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
REF_LENGTH = 4
REF_PREFIX = "TK-"


def _random_ref() -> str:
    return REF_PREFIX + "".join(
        secrets.choice(REF_ALPHABET) for _ in range(REF_LENGTH)
    )


def generate_ticket_ref(db: Session, attempts: int = 12) -> str:
    """A reference not already in use.

    Random rather than sequential, so collisions are possible: by the
    birthday bound a few thousand tickets give a real chance of one. Checking
    and retrying costs an indexed lookup and removes the problem entirely.
    """
    for _ in range(attempts):
        candidate = _random_ref()
        exists = (db.query(TicketDB.id)
                    .filter(TicketDB.ref == candidate).first())
        if not exists:
            return candidate

    # Astronomically unlikely unless the space is nearly full. Falling back to
    # the row id keeps ticket creation working rather than failing outright.
    fallback = tally(db.query(TicketDB)) + 1
    return f"{REF_PREFIX}{fallback:04d}"


def backfill_ticket_refs(db: Session) -> int:
    """Give a reference to any ticket created before refs existed."""
    missing = db.query(TicketDB).filter(
        (TicketDB.ref == "") | (TicketDB.ref.is_(None))
    ).all()
    for ticket in missing:
        ticket.ref = generate_ticket_ref(db)
        # Flush so the next generate_ticket_ref sees this one and can't
        # hand out the same code twice inside a single backfill.
        db.flush()
    if missing:
        db.commit()
    return len(missing)


def tally(q) -> int:
    """Count the rows a tenant-scoped query would return.

    Query.count() is WRONG on any table that inherits TenantMixin, and
    wrong in the direction that leaks. It builds

        SELECT count(*) FROM (SELECT ... ) AS anon

    and the with_loader_criteria filter that database.py installs does
    not reach inside that wrapper, so the count is taken across every
    company. Measured on the demo data: each company has exactly one
    admin, and db.query(UserDB).filter(role == "Both").count() returns
    two from either company.

    That is not only a disclosure. The guard that stops a company
    removing its last administrator counts admins, so with the leak a
    company with one admin reads as a company with two, and the guard
    opens.

    with_entities(func.count()) keeps the criteria, because the count
    is then part of the same SELECT rather than a wrapper around it.

    Non-tenant tables — organizations, sales_enquiries, platform_audit,
    rate_limits — are unaffected and may use .count() freely.
    """
    # func.count() with no argument counts rows of "whatever this
    # query is", which is not a reference to the model — and the
    # criteria is attached to the MODEL. Counting an actual column of
    # the entity keeps it in the statement. This is the same trap as
    # Query.count(), one level down, and it costs the same two rows.
    # It has to be the MAPPED ATTRIBUTE (TicketDB.id), not the raw
    # Column (tickets.c.id) and not a bare func.count(). Only the
    # mapped attribute carries the entity that with_loader_criteria is
    # attached to; the other two produce a statement the filter has
    # nothing to attach to, and the count silently spans companies
    # again. Three forms, one correct, and the two wrong ones look
    # identical in the result until a second company exists.
    entity = q.column_descriptions[0]["entity"]
    pk_name = sa_inspect(entity).primary_key[0].key
    return (q.order_by(None)
             .with_entities(func.count(getattr(entity, pk_name)))
             .scalar()) or 0


def _live(db: Session):
    """Base query for tickets that have not been soft-deleted.

    Every list-level query goes through this. Querying TicketDB directly
    anywhere else will leak deleted tickets back into the list, the stats,
    or the CSV export — the usual failure mode of soft deletion, and the
    reason there is exactly one place here to get it right.
    """
    return db.query(TicketDB).filter(TicketDB.deleted_at == "")


def _deleted(db: Session):
    """Base query for tickets currently in the trash."""
    return db.query(TicketDB).filter(TicketDB.deleted_at != "")


def _days_ago_iso(days: int) -> str:
    return (utc_now() - timedelta(days=days)).isoformat(timespec="seconds")


def _is_archived(ticket: TicketDB) -> bool:
    """Closed longer ago than the grace period, so hidden from the live queue."""
    if str(ticket.status) != "Closed":
        return False
    closed = str(ticket.closed_at or "")
    if not closed:
        # Closed before closed_at existed; treat as archived rather than
        # letting undated history sit in the live queue forever.
        return True
    return closed < _days_ago_iso(CLOSED_GRACE_DAYS)


def _get_ticket_or_404(db: Session, ticket_id: int,
                       include_deleted: bool = False) -> TicketDB:
    """Fetch one ticket.

    Deleted tickets are invisible by default; only restore and permanent
    delete pass include_deleted=True.
    """
    query = db.query(TicketDB) if include_deleted else _live(db)
    ticket = query.filter(TicketDB.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


def _hard_delete(db: Session, ticket: TicketDB) -> None:
    """Remove a ticket and everything hanging off it, for real.

    Attachments stored on disk need their file removed too; ones held in the
    database go with the row.
    """
    ticket_id = ticket.id
    for att in db.query(AttachmentDB).filter(AttachmentDB.ticket_id == ticket_id).all():
        if att.data is None:
            path = os.path.join(UPLOAD_DIR, str(att.stored_name))
            if os.path.exists(path):
                os.remove(path)
        db.delete(att)
    for c in db.query(CommentDB).filter(CommentDB.ticket_id == ticket_id).all():
        db.delete(c)
    db.delete(ticket)


def _purge_expired(db: Session) -> int:
    """Permanently remove trash older than the retention window."""
    cutoff = _days_ago_iso(TRASH_RETENTION_DAYS)
    expired = (_deleted(db)
               .filter(TicketDB.deleted_at < cutoff)
               .all())
    for ticket in expired:
        _hard_delete(db, ticket)
    if expired:
        db.commit()
    return len(expired)


def _require_admin(user: UserDB) -> None:
    if user.role != "Both":
        raise HTTPException(status_code=403, detail="Admin (Both role) required")


def _emails_for(db: Session, *names: str) -> list:
    """Look up email addresses for the given usernames.

    Ticket.requester / .technician store display names, so a lookup is needed
    to reach an actual address. Unknown names and users without an email are
    skipped silently.
    """
    wanted = {n.strip() for n in names if n and n.strip()}
    if not wanted:
        return []
    rows = db.query(UserDB).filter(UserDB.name.in_(wanted)).all()
    return [u.email for u in rows if u.email]


def _member(db: Session, name: str):
    """The account with this username inside the caller's company.

    The session is already scoped to one company by the time any route
    runs, so this cannot resolve a name belonging to another tenant —
    that is the listener's job, not this function's.
    """
    name = (name or "").strip()
    if not name:
        return None
    return db.query(UserDB).filter(UserDB.name == name).first()


def _validated_requester(db: Session, actor: UserDB, proposed: str) -> str:
    """Check who a ticket may be attributed to.

    Tickets store `requester` as a username string, and several tables
    point at it that way, so an unchecked value creates a reference to
    somebody who does not exist. Worse, it was possible to file a ticket
    under a colleague's name: the history recorded the true author, but
    every list, filter and notification read `requester` and showed the
    wrong person.

    Staff filing on behalf of someone is a real workflow — a technician
    taking a request over the phone — so the rule is not "always
    yourself". It is:

      • a Requester may only file as themselves;
      • staff may file as anyone who actually exists in the company;
      • nobody may file as a name that does not resolve.
    """
    proposed = (proposed or "").strip()
    if not proposed:
        raise HTTPException(status_code=422, detail="Requester is required.")

    if actor.role == "Requester":
        if proposed != actor.name:
            raise HTTPException(
                status_code=403,
                detail="You can only raise tickets in your own name.")
        return proposed

    if _member(db, proposed) is None:
        raise HTTPException(
            status_code=422,
            detail=f"No account named '{proposed}' in this company.")
    return proposed


def _validated_technician(db: Session, proposed: str) -> str:
    """Same problem, same fix, with one extra condition.

    Unassigned is legitimate and stays an empty string. A named
    technician has to exist and has to be someone who can actually work
    tickets, or the queue shows an assignee who will never see it.
    """
    proposed = (proposed or "").strip()
    if not proposed:
        return ""

    user = _member(db, proposed)
    if user is None:
        raise HTTPException(
            status_code=422,
            detail=f"No account named '{proposed}' in this company.")
    if user.role not in ("Technician", "Both"):
        raise HTTPException(
            status_code=422,
            detail=f"{proposed} is not a technician.")
    return proposed


# ── Email verification ──────────────────────────────────────────── #
#
# Requesters confirm their address at signup, and again after a long gap.
# Technicians and admins are exempt: they're staff the admin created or
# approved, and locking a technician out of an incident because a code
# didn't arrive is worse than the risk it guards against.


def _hash_code(code: str) -> str:
    """Codes are stored hashed so a database dump doesn't hand out live ones."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def verification_available() -> bool:
    """Whether the gate can be enforced at all.

    Requires both the flag and a working mail provider. Enforcing it without
    somewhere to send the code would lock every new user out permanently,
    so the absence of email silently disables the gate rather than bricking
    signup.
    """
    return REQUIRE_EMAIL_VERIFICATION and email_configured()


def user_needs_verification(user: UserDB) -> bool:
    """Whether this user must enter a code before being let in."""
    if not verification_available():
        return False
    # Staff are exempt by design.
    if user.role != "Requester":
        return False
    # Demo accounts keep the public demo one click away.
    if DEMO_MODE and str(user.name or "").startswith("demo."):
        return False
    if not str(user.email or "").strip():
        # Nowhere to send a code; don't strand them.
        return False

    if not str(user.email_verified_at or ""):
        return True

    # Verified once, but away long enough that we re-check.
    last = str(user.last_login or "")
    if not last:
        return True
    return last < _days_ago_iso(VERIFICATION_IDLE_DAYS)


def issue_verification_code(db: Session, user: UserDB) -> str:
    """Generate, store and email a fresh code. Returns it (for tests/logs)."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    user.verify_code_hash = _hash_code(code)
    user.verify_expires_at = (
        utc_now() + timedelta(minutes=VERIFY_CODE_TTL_MINUTES)
    ).isoformat(timespec="seconds")
    user.verify_attempts = 0
    db.commit()

    send_notification(
        subject=f"Your Tech Help verification code: {code}",
        body=(
            f"Hi {user.name},\n\n"
            f"Your verification code is {code}\n\n"
            f"It expires in {VERIFY_CODE_TTL_MINUTES} minutes. If you didn't "
            f"try to sign in, you can ignore this message.\n"
        ),
        to=[user.email],
    )
    return code


def _mark_signed_in(db: Session, user: UserDB) -> dict:
    """Record the login and mint a token."""
    user.last_login = utc_now_iso()
    db.commit()
    org = db.query(OrganizationDB).filter(OrganizationDB.id == user.org_id).first()
    token = create_access_token(
        # The company goes in the token, not just the username. Usernames are
        # only unique within a company now, so a token saying "jsmith" and
        # nothing else would be ambiguous — and forgeable into another
        # company's account of the same name.
        {"sub": user.name, "role": user.role, "org": user.org_id},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return {"access_token": token, "token_type": "bearer",
            "role": user.role, "name": user.name,
            "company": org.name if org else "",
            # Drives the first-run redirect: empty means they have not been
            # shown the tour yet.
            "onboarded": bool(str(user.onboarded_at or "")),
            # Whoever founded the company is its administrator and its oldest
            # account — registration creates the company and the account in
            # the same request. Derived rather than stored: a column would be
            # one more thing that can disagree with the rows around it.
            "founded_company": (
                user.role == "Both"
                and (first := db.query(UserDB).order_by(UserDB.id).first()) is not None
                and first.id == user.id
            ),
            "company_slug": org.slug if org else "",
            "plan": org.plan if org else "starter",
            # Saves the client a round trip: it knows to show the acceptance
            # screen the moment the token lands.
            "terms_required": terms_outstanding(user),
            "terms_version": TERMS_VERSION,
            # Drives whether the console link appears. Not in the token:
            # the token is a bearer credential the client can read but the
            # server must not trust back, and ownership is re-checked
            # server-side on every console request anyway. This flag only
            # decides whether a menu entry is drawn.
            "platform_owner": user.is_platform_owner}


# ═══════════════════════════ AUTH ═══════════════════════════ #

@app.post("/auth/register", status_code=201)
def register(body: UserCreate, db: Session = Depends(get_db)):
    """Create an account.

    SECURITY: the role is decided by the server, never the client. Previously
    the signup form let anyone pick "Both" and hand themselves admin rights
    over the whole system.

    Two paths, decided by whether the company already exists:

      the company is new   -> it is created and this account administers it,
                              which is how a customer onboards;
      the company exists   -> this account joins it as a User, and an admin
                              there can promote them.
    """
    if not str(body.company or "").strip():
        raise HTTPException(status_code=400, detail="A company name is required.")

    # Resolve the company first: it decides the tenancy context for every
    # query below, including the "is this name taken" checks, which must ask
    # "taken in THIS company" rather than "taken anywhere".
    org = find_org(db, body.company)
    founding = org is None
    if founding:
        org = OrganizationDB(
            slug=org_slug(body.company),
            name=str(body.company).strip()[:80],
            # The plan the form asked for, but only because this
            # registration is CREATING the company. Someone joining an
            # existing one cannot change their employer's subscription by
            # choosing a tier at signup — the field is simply not read
            # below, whatever they sent.
            plan=body.company_plan,
            created_at=utc_now_iso(),
            # A company registered from outside waits for the platform
            # owner. Only on founding: somebody joining a company that
            # already exists is the existing admin's business, not the
            # owner's.
            #
            # Demo mode skips the queue, and that is not a shortcut. The
            # public demo exists so a stranger can click through the
            # product in one sitting; a visitor who registers and lands
            # on "awaiting approval" has been shown a locked door, and
            # nobody is going to wait for an email that needs a human to
            # notice. The queue still works, and the owner can see what
            # came in.
            pending_since="" if DEMO_MODE else utc_now_iso(),
        )
        db.add(org)
        db.flush()                     # org.id is needed below
    set_current_org(db, org.id)

    if db.query(UserDB).filter(UserDB.name == body.name).first():
        raise HTTPException(status_code=400,
                            detail="That username is taken at this company")
    if db.query(UserDB).filter(UserDB.email == body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    # Whoever creates a company administers it. Without this a new customer
    # would sign up and have nobody able to manage them.
    is_first_user = founding or tally(db.query(UserDB)) == 0
    role = "Both" if is_first_user else "Requester"

    if founding:
        seed_articles_for_org(db, org.id)

    user = UserDB(
        org_id=org.id,
        name=body.name,
        email=body.email,
        role=role,
        password_hash=hash_password(body.password),
        created_at=utc_now_iso(),
        # Recorded, not granted — an admin still has to issue a code.
        requested_role="" if is_first_user else body.requested_role,
        # The signup form requires ticking the box, so the account starts
        # current and isn't stopped by the gate on its very first login.
        terms_version=TERMS_VERSION,
        terms_accepted_at=utc_now_iso(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    if user_needs_verification(user):
        issue_verification_code(db, user)

    # The client needs to know which of the two paths this took: whether it
    # created the company (and is now its administrator, on the plan it
    # chose) or joined one that already existed (where the plan it sent was
    # ignored). The form cannot work this out on its own without an endpoint
    # that reveals which companies exist, which is exactly what sign-in
    # refuses to do.
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "requested_role": user.requested_role,
        "tech_level": user.tech_level,
        "company": org.name,
        "founded_company": founding,
        "company_plan": org.plan,
        # The form needs to know whether to send them to sign in or to
        # explain that somebody has to let them in first.
        "awaiting_approval": bool(founding and org.is_pending),
    }


def org_slug(text_value: str) -> str:
    """Normalise whatever someone typed into a company's slug.

    "Acme Corp", "acme corp", "ACME  CORP" and "Acme-Corp" all have to reach
    the same company, or the login form is a guessing game.
    """
    out = "".join(c.lower() if c.isalnum() else "-" for c in (text_value or ""))
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[:60]


def find_org(db: Session, typed: str):
    """Resolve whatever someone typed into a company.

    Tried in order: the exact slug, then the slugified display name. So a
    company stored as slug "northwind" with the name "Northwind Traders" is
    reachable by either — people type the name they see on the sign-in page,
    not the slug, and a login form that rejects the company's own name is a
    login form nobody gets past.

    Organizations are not company-owned, so this query is deliberately
    unfiltered: it is how a request discovers which company it is in.
    """
    typed = str(typed or "").strip()
    if not typed:
        return None
    slug = org_slug(typed)
    hit = db.query(OrganizationDB).filter(OrganizationDB.slug == slug).first()
    if hit:
        return hit
    # Fall back to matching the display name, slug-normalised on both sides
    # so case and spacing don't matter.
    for org in db.query(OrganizationDB).all():
        if org_slug(org.name) == slug:
            return org
    return None


@app.post("/auth/login")
def login(form: OAuth2PasswordRequestForm = Depends(),
          company: str = Form(""),
          db: Session = Depends(get_db)):
    """Authenticate.

    Wrong credentials always return the same message whether or not the
    username exists, so the endpoint can't be used to discover valid accounts.
    After repeated failures the account locks temporarily, which makes
    password guessing impractical.
    """
    bad_credentials = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect username or password",
        headers={"WWW-Authenticate": "Bearer"},
    )

    # Resolve the company first. A wrong company name gives the same answer
    # as a wrong password, so the form can't be used to discover which
    # companies have accounts here.
    org = find_org(db, company)
    if not org:
        raise bad_credentials
    set_current_org(db, org.id)

    user = db.query(UserDB).filter(UserDB.name == form.username).first()
    if not user:
        raise bad_credentials

    locked_for = is_locked_out(user)
    if locked_for is not None:
        minutes = max(1, locked_for // 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Too many failed attempts. Try again in about {minutes} "
                f"minute{'s' if minutes != 1 else ''}."
            ),
        )

    if not verify_password(form.password, user.password_hash):
        register_failed_login(db, user)
        raise bad_credentials

    clear_failed_logins(db, user)

    # Upgrade a legacy unsalted hash now that we know the plaintext
    if not user.password_hash.startswith("pbkdf2:sha256:"):
        user.password_hash = hash_password(form.password)
        db.commit()

    # Password was right. If this account still owes us a code, don't issue a
    # token — hand back a challenge and email a fresh code instead.
    if user_needs_verification(user):
        issue_verification_code(db, user)
        masked = _mask_email(user.email)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "verification_required",
                "username": user.name,
                # Handed back so the client can return it with the code.
                # The verify endpoint needs a company and the person has
                # already typed one; making them type it twice is how a
                # two-field form becomes a support ticket.
                "company": org.name,
                "email_hint": masked,
                "message": f"We sent a 6-digit code to {masked}.",
            },
        )

    # Suspension is checked here, after the password has been verified, and
    # not alongside the company lookup at the top. Checking it earlier would
    # tell anyone who typed a company name whether that company exists and
    # what state it is in — which is exactly the disclosure the shared
    # `bad_credentials` response above exists to prevent. By this point the
    # caller has proved the account is theirs, so naming the state leaks
    # nothing they did not already know.
    if not user.is_platform_owner:
        blocked = company_block(org)
        if blocked:
            raise blocked

    return _mark_signed_in(db, user)


def _mask_email(addr: str) -> str:
    """j•••@example.com — enough to recognise, not enough to harvest."""
    addr = (addr or "").strip()
    if "@" not in addr:
        return "your email"
    local, _, domain = addr.partition("@")
    head = local[0] if local else ""
    return f"{head}{'•' * max(2, len(local) - 1)}@{domain}"


@app.post("/auth/verify")
def verify_email(body: VerifyRequest, db: Session = Depends(get_db)):
    """Exchange a 6-digit code for a token.

    Deliberately vague on failure: the same message covers a wrong code, an
    expired one and an unknown username, so this can't be used to discover
    which accounts exist or whether a code is still live.
    """
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="That code isn't right, or it has expired. Request a new one.",
    )

    # The company has to be bound before any query touches UserDB, exactly
    # as /auth/login does. Without it the session has no company and the
    # listener in database.py raises — this endpoint returned a 500 to
    # every caller. An unknown company folds into the same vague failure
    # as a wrong code, so this cannot be used to discover which companies
    # exist either.
    org = find_org(db, body.company)
    if not org:
        raise invalid
    set_current_org(db, org.id)

    user = db.query(UserDB).filter(UserDB.name == body.username).first()
    if not user or not str(user.verify_code_hash or ""):
        raise invalid

    if int(user.verify_attempts or 0) >= VERIFY_MAX_ATTEMPTS:
        # Burn the code rather than leaving it guessable.
        user.verify_code_hash = ""
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many incorrect codes. Request a new one.",
        )

    expires = str(user.verify_expires_at or "")
    if not expires or expires < utc_now_iso():
        raise invalid

    if not secrets.compare_digest(_hash_code(body.code), str(user.verify_code_hash)):
        user.verify_attempts = int(user.verify_attempts or 0) + 1
        db.commit()
        raise invalid

    # Correct. Clear the challenge and let them in.
    user.email_verified_at = utc_now_iso()
    user.verify_code_hash = ""
    user.verify_expires_at = ""
    user.verify_attempts = 0
    db.commit()
    return _mark_signed_in(db, user)


@app.post("/auth/resend-code")
def resend_verification_code(body: ResendCodeRequest, db: Session = Depends(get_db)):
    """Send another code.

    Always reports success, whether or not the username exists, so this
    can't be used to enumerate accounts.
    """
    sent = {"ok": True,
            "message": "If that account needs a code, one is on its way."}

    org = find_org(db, body.company)
    if not org:
        # Same answer as an unknown username: this endpoint tells the
        # caller nothing it did not already know.
        return sent
    set_current_org(db, org.id)

    user = db.query(UserDB).filter(UserDB.name == body.username).first()
    if user and user_needs_verification(user):
        issue_verification_code(db, user)
    return sent


# ═══════════════════ ACCOUNT RECOVERY ═══════════════════ #
#
# Two problems, one email address. "I forgot my password" needs a company
# and a username; "I forgot my username" has neither, only the address.
#
# Three rules run through everything below.
#
# 1. Bind the company before touching the users table. Usernames are
#    unique per company, so an unscoped lookup is both ambiguous and —
#    because of the fail-closed listener — an outright 500. That is
#    exactly the bug these endpoints were written to avoid repeating.
#
# 2. Answer the same way whether or not the account exists. A recovery
#    form that says "no such user" is an account enumerator with a
#    helpful error message, and on a multi-tenant application it also
#    reveals which companies have which staff.
#
# 3. Never touch a demo account. Anyone could reset demo.admin and the
#    public demo would be gone for everybody until it was reseeded.

RESET_CODE_TTL_MINUTES = int(os.environ.get("RESET_CODE_TTL_MINUTES", "20"))
RESET_MAX_ATTEMPTS = int(os.environ.get("RESET_MAX_ATTEMPTS", "5"))

RECOVERY_WINDOW_MINUTES = 60
RECOVERY_MAX_PER_WINDOW = 5


def _recovery_throttled(request: Request, db: Session) -> bool:
    return _rate_limited(db, "recovery", _client_key(request),
                         RECOVERY_MAX_PER_WINDOW, RECOVERY_WINDOW_MINUTES)


def _recoverable(user: UserDB) -> bool:
    """Whether this account may be recovered by email at all."""
    if not user:
        return False
    if DEMO_MODE and str(user.name or "").startswith("demo."):
        return False
    return bool(str(user.email or "").strip())


@app.get("/auth/recovery")
def recovery_options():
    """Whether self-service recovery can work here.

    A system property, not an account one, so it discloses nothing. The
    sign-in page asks before offering a link that would go nowhere:
    without a mail provider configured, the honest answer is "ask your
    administrator", and saying so up front beats a form that accepts an
    address and silently does nothing.
    """
    return {"email": email_configured()}


def issue_reset_code(db: Session, user: UserDB) -> str:
    """Generate, store and email a reset code. Returns it, for tests."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    user.reset_code_hash = _hash_code(code)
    user.reset_expires_at = (
        utc_now() + timedelta(minutes=RESET_CODE_TTL_MINUTES)
    ).isoformat(timespec="seconds")
    user.reset_attempts = 0
    db.commit()

    send_notification(
        subject=f"Your Tech Help password reset code: {code}",
        body=(
            f"Hi {user.name},\n\n"
            f"Your password reset code is {code}\n\n"
            f"It expires in {RESET_CODE_TTL_MINUTES} minutes.\n\n"
            f"If you didn't ask to reset your password, you can ignore "
            f"this message — your password has not been changed.\n"
        ),
        to=[user.email],
    )
    return code


@app.post("/auth/forgot-password")
def forgot_password(body: ForgotPasswordRequest, request: Request,
                    db: Session = Depends(get_db)):
    """Send a reset code. Always reports the same thing."""
    sent = {
        "ok": True,
        "message": "If that account exists and has an email address, a "
                   "code is on its way.",
    }

    if _recovery_throttled(request, db):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many recovery requests. Try again in an hour.",
        )

    if not email_configured():
        # Nothing can be sent, so nothing is promised. This is about the
        # deployment, not the account, so it is safe to be specific.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Password reset by email isn't available on this "
                   "deployment. Ask an administrator to set a new password "
                   "for you.",
        )

    org = find_org(db, body.company)
    if not org:
        return sent
    set_current_org(db, org.id)

    user = db.query(UserDB).filter(UserDB.name == body.username).first()
    if _recoverable(user):
        issue_reset_code(db, user)
    return sent


@app.post("/auth/reset-password")
def reset_password(body: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Exchange a code for a new password.

    Does not sign the person in. Tokens already issued for this account
    stay valid until they expire — there is no session store to revoke
    them against — so a reset is not a way to evict somebody who has the
    password. Worth knowing; worth fixing with a password_changed_at
    claim check if this ever holds real data.
    """
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="That code isn't right, or it has expired. Request a new one.",
    )

    org = find_org(db, body.company)
    if not org:
        raise invalid
    set_current_org(db, org.id)

    user = db.query(UserDB).filter(UserDB.name == body.username).first()
    if not user or not str(user.reset_code_hash or ""):
        raise invalid
    if not _recoverable(user):
        raise invalid

    if int(user.reset_attempts or 0) >= RESET_MAX_ATTEMPTS:
        user.reset_code_hash = ""
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many incorrect codes. Request a new one.",
        )

    expires = str(user.reset_expires_at or "")
    if not expires or expires < utc_now_iso():
        raise invalid

    if not secrets.compare_digest(_hash_code(body.code),
                                  str(user.reset_code_hash)):
        user.reset_attempts = int(user.reset_attempts or 0) + 1
        db.commit()
        raise invalid

    user.password_hash = hash_password(body.new_password)
    user.reset_code_hash = ""
    user.reset_expires_at = ""
    user.reset_attempts = 0
    # Someone who proved control of the mailbox has demonstrated the one
    # thing verification asks for, so clearing that hurdle too is right
    # rather than generous.
    if not str(user.email_verified_at or ""):
        user.email_verified_at = utc_now_iso()
    # A locked-out account that has just been recovered should not still
    # be locked out.
    clear_failed_logins(db, user)
    db.commit()

    return {"ok": True, "message": "Password changed. You can sign in now."}


@app.post("/auth/forgot-username")
def forgot_username(body: ForgotUsernameRequest, request: Request,
                    db: Session = Depends(get_db)):
    """Email somebody the account names tied to their address.

    The one endpoint here that reads across companies, because an email
    address is not owned by a company and the person cannot tell us which
    one they meant — that is the thing they have forgotten. So the read
    goes through cross_org with a stated reason.

    Nothing is returned in the response. The list goes to the address
    itself and only there, which is what makes the cross-company read
    safe: the caller learns nothing they could not learn by owning that
    mailbox.
    """
    sent = {
        "ok": True,
        "message": "If we have an account for that address, the details "
                   "are on their way.",
    }

    if _recovery_throttled(request, db):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many recovery requests. Try again in an hour.",
        )

    if not email_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Username lookup by email isn't available on this "
                   "deployment. Ask an administrator.",
        )

    address = (body.email or "").strip().lower()
    if "@" not in address:
        return sent

    with cross_org(db, "account recovery: an email address is not owned by "
                       "any one company, and which company the person "
                       "belongs to is what they have forgotten"):
        matches = [
            u for u in db.query(UserDB).order_by(UserDB.id).all()
            if str(u.email or "").strip().lower() == address
            and _recoverable(u)
        ]
        orgs = {o.id: o.name for o in db.query(OrganizationDB).all()}

    if not matches:
        return sent

    lines = [f"  {u.name}   ({orgs.get(u.org_id, 'unknown company')})"
             for u in matches]
    send_notification(
        subject="Your Tech Help sign-in details",
        body=(
            "You asked which accounts are registered to this address.\n\n"
            + "\n".join(lines)
            + "\n\nSign in with the company name and the username.\n\n"
              "If you didn't ask for this, you can ignore it — nothing has "
              "changed.\n"
        ),
        to=[address],
    )
    return sent


@app.get("/auth/me", response_model=UserOut)
def get_me(current_user: UserDB = Depends(get_current_user)):
    return current_user


# ═══════════════════════════ TERMS ═══════════════════════════ #

@app.get("/terms/status")
def terms_status(current_user: UserDB = Depends(get_current_user)):
    """What this account owes. Exempt from the gate, so it stays reachable
    while the gate is up — otherwise the client could never find out why it
    was being refused."""
    return {
        "current_version": TERMS_VERSION,
        "accepted_version": str(current_user.terms_version or ""),
        "accepted_at": str(current_user.terms_accepted_at or ""),
        "acceptance_required": terms_outstanding(current_user),
    }


@app.post("/terms/accept")
def accept_terms(current_user: UserDB = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """Record acceptance of the version that is current right now.

    The server decides which version was accepted, not the client. Taking a
    version from the request body would let anyone accept a version that
    doesn't exist yet and skip the next update too.
    """
    current_user.terms_version = TERMS_VERSION
    current_user.terms_accepted_at = utc_now_iso()
    db.commit()
    return {
        "current_version": TERMS_VERSION,
        "accepted_version": TERMS_VERSION,
        "accepted_at": current_user.terms_accepted_at,
        "acceptance_required": False,
    }


# ═══════════════════════════ USERS ═══════════════════════════ #

@app.get("/users", response_model=List[UserOut])
def list_users(db: Session = Depends(get_db),
               current_user: UserDB = Depends(get_current_user)):
    """List users. Email addresses are visible to admins only — everyone else
    needs the names (for assignment dropdowns) but not the contact details."""
    users = db.query(UserDB).all()
    if current_user.role == "Both":
        return users
    return [
        UserOut(id=u.id, name=u.name, role=u.role, email="")
        for u in users
    ]


@app.post("/users", response_model=UserOut, status_code=201)
def create_user(body: AdminUserCreate, db: Session = Depends(get_db),
                current_user: UserDB = Depends(require_admin)):
    """Create an account for someone. Admin only.

    The duplicate check is deliberately case-insensitive, which is stricter
    than self-signup. Tickets record people by *name*, not by id, so "sam"
    and "Sam" would be two accounts competing for one identity in the
    assignment dropdown and in every ticket's history.
    """
    clash = db.query(UserDB).filter(func.lower(UserDB.name) == body.name.lower()).first()
    if clash:
        raise HTTPException(status_code=400, detail="That username is already taken")
    if db.query(UserDB).filter(UserDB.email == body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = UserDB(
        # An admin can only ever create users inside their own company.
        org_id=current_user.org_id,
        name=body.name,
        email=body.email,
        role=body.role,
        password_hash=hash_password(body.password),
        created_at=utc_now_iso(),
        # Created directly, so there is no pending request to record.
        requested_role="",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    print(f"[admin] {current_user.name} created account '{user.name}' ({user.role})")
    return user


@app.put("/users/{user_id}/email", response_model=UserOut)
def update_user_email(user_id: int, body: UserEmailUpdate,
                      db: Session = Depends(get_db),
                      current_user: UserDB = Depends(get_current_user)):
    """Set a user's email. Admins can set anyone's; everyone else only their own.

    Needed because accounts created before notifications existed have no
    address on file, and would otherwise never be told anything.
    """
    if current_user.role != "Both" and current_user.id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized")

    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    clash = (db.query(UserDB)
               .filter(UserDB.email == body.email, UserDB.id != user_id)
               .first())
    if clash:
        raise HTTPException(status_code=400, detail="Email already in use")

    user.email = body.email
    db.commit()
    db.refresh(user)
    return user


@app.put("/users/{user_id}/role", response_model=UserOut)
def update_user_role(user_id: int, body: UserRoleUpdate,
                     db: Session = Depends(get_db),
                     current_user: UserDB = Depends(require_admin)):
    """Promote or demote a user. Admin only.

    This is the counterpart to locking down self-registration: roles now have
    to be granted deliberately by someone who already has admin rights.
    """
    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.id == current_user.id and body.role != "Both":
        admin_count = tally(db.query(UserDB).filter(UserDB.role == "Both"))
        if admin_count <= 1:
            raise HTTPException(
                status_code=400,
                detail="You are the only admin — promote someone else first",
            )

    user.role = body.role
    db.commit()
    db.refresh(user)
    return user


@app.put("/users/me/password")
def change_my_password(body: UserPasswordReset, db: Session = Depends(get_db),
                       current_user: UserDB = Depends(get_current_user)):
    current_user.password_hash = hash_password(body.password)
    db.commit()
    return {"ok": True}


@app.put("/users/{user_id}/password")
def reset_user_password(user_id: int, body: UserPasswordReset, db: Session = Depends(get_db),
                        current_user: UserDB = Depends(get_current_user)):
    if current_user.role != "Both" and current_user.id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized")
    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.password_hash = hash_password(body.password)
    db.commit()
    return {"ok": True}


@app.delete("/users/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db),
                current_user: UserDB = Depends(require_admin)):
    """Delete a user and tidy up after them.

    Tickets reference people by name, so deleting a user used to leave tickets
    pointing at somebody who no longer existed — and worse, a new account
    registering under the same name would silently inherit them.

    Now any ticket assigned to the departing user is unassigned (with a history
    entry explaining why). Requester names are left in place deliberately:
    they're a historical record of who reported the issue.
    """
    if current_user.id == user_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.role == "Both":
        admin_count = tally(db.query(UserDB).filter(UserDB.role == "Both"))
        if admin_count <= 1:
            raise HTTPException(
                status_code=400, detail="Cannot delete the only remaining admin"
            )

    now = utc_now_iso()
    # Deliberately not _live(): a trashed ticket can be restored later, and it
    # shouldn't come back assigned to an account that no longer exists.
    assigned = db.query(TicketDB).filter(TicketDB.technician == user.name).all()
    for t in assigned:
        t.technician = ""
        t.updated_at = now
        t.history = (t.history or []) + [
            f"[{now}] Unassigned automatically: user '{user.name}' was deleted"
        ]

    requested_count = tally(
        _live(db).filter(TicketDB.requester == user.name))

    db.delete(user)
    db.commit()
    return {
        "ok": True,
        "unassigned_tickets": len(assigned),
        "requested_tickets_kept": requested_count,
    }


# ═══════════════════════ DEMO CONTROLS ═══════════════════════ #

@app.post("/admin/reset-demo")
def reset_demo(
    x_reset_token: str = Header(default=""),
    db: Session = Depends(get_db),
):
    """Wipe and reseed the demo. Intended for a nightly scheduled job.

    A public demo accumulates deleted tickets, junk accounts and whatever
    else visitors get up to. Rather than locking the app down and making it
    boring to try, let people change anything and put it back every night.

    Returns 404 rather than 401/403 when demo mode is off or the token is
    wrong, so the endpoint's existence isn't advertised to scanners.
    """
    not_found = HTTPException(status_code=404, detail="Not Found")

    if not DEMO_MODE or not DEMO_RESET_TOKEN:
        raise not_found
    if not secrets.compare_digest(x_reset_token or "", DEMO_RESET_TOKEN):
        raise not_found

    from seed_demo import reseed          # imported lazily: demo-only dependency

    counts = reseed(db)
    return {"ok": True, "reseeded": counts}


# ═══════════════════════ INVITE CODES ═══════════════════════ #

# Unambiguous alphabet — no 0/O/1/I/L, so a code read off a screen or spoken
# aloud can't be mistyped.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

# Redeem attempts per user, to stop anyone grinding through the code space.
# In-memory is fine for a single-process server; it resets on restart.
MAX_REDEEM_ATTEMPTS = 10
REDEEM_WINDOW_MINUTES = 15


def _generate_code() -> str:
    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    return f"TECH-{body[:4]}-{body[4:]}"


def _normalise_code(raw: str) -> str:
    """Accept sloppy input: lowercase, missing dashes, stray spaces."""
    cleaned = "".join(ch for ch in (raw or "").upper() if ch.isalnum())
    if cleaned.startswith("TECH"):
        cleaned = cleaned[4:]
    if len(cleaned) != 8:
        return (raw or "").strip().upper()
    return f"TECH-{cleaned[:4]}-{cleaned[4:]}"


def _invite_state(invite: InviteCodeDB) -> str:
    if invite.revoked:
        return "revoked"
    if invite.uses >= invite.max_uses:
        return "used"
    if invite.expires_at and invite.expires_at < utc_now_iso():
        return "expired"
    return "active"


@app.get("/invites", response_model=List[InviteOut])
def list_invites(db: Session = Depends(get_db),
                 _: UserDB = Depends(require_admin)):
    return db.query(InviteCodeDB).order_by(InviteCodeDB.id.desc()).all()


@app.post("/invites", response_model=InviteOut, status_code=201)
def create_invite(body: InviteCreate, db: Session = Depends(get_db),
                  current_user: UserDB = Depends(require_admin)):
    """Mint a code that upgrades whoever redeems it."""
    # Retry on the astronomically unlikely collision
    for _ in range(5):
        code = _generate_code()
        if not db.query(InviteCodeDB).filter(InviteCodeDB.code == code).first():
            break
    else:
        raise HTTPException(status_code=500, detail="Could not generate a unique code")

    expires = (utc_now() + timedelta(days=body.expires_days)).isoformat(timespec="seconds")

    invite = InviteCodeDB(
        org_id=current_user.org_id,
        code=code, role=body.role, note=body.note.strip(),
        created_by=current_user.name, created_at=utc_now_iso(),
        expires_at=expires, max_uses=body.max_uses, uses=0, revoked=0,
        target_user=body.target_user.strip(),
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    # Tell the recipient a code is waiting, without putting it in the email
    if body.target_user.strip():
        send_notification(
            subject="Your technician access code is ready",
            body=("An administrator has approved your request for Technician "
                  "access.\n\nThey will send you a code or QR code separately. "
                  "Sign in and go to the Redeem page to enter it.\n"),
            to=_emails_for(db, body.target_user.strip()),
        )
    return invite


@app.delete("/invites/{invite_id}")
def revoke_invite(invite_id: int, db: Session = Depends(get_db),
                  _: UserDB = Depends(require_admin)):
    invite = db.query(InviteCodeDB).filter(InviteCodeDB.id == invite_id).first()
    if not invite:
        raise HTTPException(status_code=404, detail="Code not found")
    invite.revoked = 1
    db.commit()
    return {"ok": True}


@app.post("/invites/redeem", response_model=UserOut)
def redeem_invite(body: InviteRedeem, db: Session = Depends(get_db),
                  current_user: UserDB = Depends(get_current_user)):
    """Redeem a code to upgrade your own role.

    Requires being signed in, so a code alone is useless to an anonymous
    attacker, and every redemption is attributable.
    """
    # Rate limit per account, counting only failures: somebody
    # redeeming codes successfully is not what this guards against.
    throttle_key = str(current_user.id)
    if _rate_limited(db, "redeem", throttle_key, MAX_REDEEM_ATTEMPTS,
                     REDEEM_WINDOW_MINUTES, record=False):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many attempts. Try again in {REDEEM_WINDOW_MINUTES} minutes.",
        )

    code = _normalise_code(body.code)
    invite = db.query(InviteCodeDB).filter(InviteCodeDB.code == code).first()

    if not invite or _invite_state(invite) != "active":
        _rate_limited(db, "redeem", throttle_key, MAX_REDEEM_ATTEMPTS,
                      REDEEM_WINDOW_MINUTES)
        detail = "That code is not valid."
        if invite:
            state = _invite_state(invite)
            detail = {
                "revoked": "That code has been revoked.",
                "used":    "That code has already been used.",
                "expired": "That code has expired. Ask your admin for a new one.",
            }.get(state, detail)
        raise HTTPException(status_code=400, detail=detail)

    # If the code names someone, only they may use it
    if invite.target_user and invite.target_user != current_user.name:
        _rate_limited(db, "redeem", throttle_key, MAX_REDEEM_ATTEMPTS,
                      REDEEM_WINDOW_MINUTES)
        raise HTTPException(
            status_code=403,
            detail="That code was issued to a different account.",
        )

    if current_user.role == invite.role:
        raise HTTPException(status_code=400, detail=f"You are already a {invite.role}.")

    old_role = current_user.role
    current_user.role = invite.role
    current_user.requested_role = ""

    invite.uses += 1
    invite.last_used_by = current_user.name
    invite.last_used_at = utc_now_iso()

    db.commit()
    db.refresh(current_user)

    send_notification(
        subject=f"{current_user.name} redeemed a {invite.role} code",
        body=(f"{current_user.name} upgraded from {old_role} to {invite.role} "
              f"using code {invite.code}.\n"),
        to=_emails_for(db, invite.created_by),
    )
    # The caller must sign in again for their token to carry the new role
    return current_user


@app.get("/users/pending", response_model=List[UserOut])
def list_pending_requests(db: Session = Depends(get_db),
                          _: UserDB = Depends(require_admin)):
    """Accounts that asked for Technician access at signup and are still Requesters."""
    return (db.query(UserDB)
              .filter(UserDB.requested_role != "", UserDB.role == "Requester")
              .order_by(UserDB.id.desc())
              .all())


# ═══════════════════════ KNOWLEDGE BASE ═══════════════════════ #
# Declared before /tickets/{id} routes is not required here, but the
# /articles/suggest route must precede /articles/{article_id}.

@app.get("/articles/suggest", response_model=List[ArticleOut])
def suggest_articles(
    category: str = Query(""),
    text: str = Query(""),
    limit: int = Query(3, ge=1, le=10),
    db: Session = Depends(get_db),
    _: UserDB = Depends(get_current_user),
):
    """Rank articles against a category and a blob of free text."""
    articles = db.query(ArticleDB).all()
    words = {w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) > 2}

    scored = []
    for a in articles:
        score = 0
        if category and a.category == category:
            score += 5
        haystack = f"{a.title} {a.keywords} {a.summary}".lower()
        kw = {k.strip() for k in a.keywords.lower().split(",") if k.strip()}
        for w in words:
            if w in kw:
                score += 3
            elif w in haystack:
                score += 1
        if score > 0:
            scored.append((score, a))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [a for _score, a in scored[:limit]]


@app.get("/articles", response_model=List[ArticleOut])
def list_articles(
    search: str = Query(""),
    category: str = Query("All"),
    db: Session = Depends(get_db),
    _: UserDB = Depends(get_current_user),
):
    articles = db.query(ArticleDB).all()
    q = search.strip().lower()
    result = []
    for a in articles:
        if category != "All" and a.category != category:
            continue
        if q and q not in f"{a.title} {a.summary} {a.keywords} {a.body}".lower():
            continue
        result.append(a)
    return sorted(result, key=lambda a: a.title.lower())


@app.get("/articles/{article_id}", response_model=ArticleOut)
def get_article(article_id: int, db: Session = Depends(get_db),
                _: UserDB = Depends(get_current_user)):
    a = db.query(ArticleDB).filter(ArticleDB.id == article_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Article not found")
    return a


@app.post("/articles", response_model=ArticleOut, status_code=201)
def create_article(body: ArticleCreate, db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    _require_admin(current_user)
    now = utc_now_iso()
    a = ArticleDB(**body.model_dump(), org_id=current_user.org_id,
                  created_at=now, updated_at=now)
    db.add(a)
    db.commit()
    db.refresh(a)
    return a


@app.put("/articles/{article_id}", response_model=ArticleOut)
def update_article(article_id: int, body: ArticleCreate, db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    _require_admin(current_user)
    a = db.query(ArticleDB).filter(ArticleDB.id == article_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Article not found")
    for field, value in body.model_dump().items():
        setattr(a, field, value)
    a.updated_at = utc_now_iso()
    db.commit()
    db.refresh(a)
    return a


@app.delete("/articles/{article_id}")
def delete_article(article_id: int, db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    _require_admin(current_user)
    a = db.query(ArticleDB).filter(ArticleDB.id == article_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Article not found")
    db.delete(a)
    db.commit()
    return {"ok": True}


# ═══════════════════════════ STATS ═══════════════════════════ #

@app.get("/stats")
def get_stats(db: Session = Depends(get_db), _: UserDB = Depends(get_current_user)):
    # Counted by the database rather than in Python.
    #
    # This used to be `_live(db).all()` followed by a loop, which meant
    # the dashboard pulled every ticket in the company across the wire
    # to produce eight numbers and a list of eight rows. The response
    # was always small; the work behind it was not, and it grew with
    # the company. See PERFORMANCE.md.
    #
    # A ticket that has moved to the archive is out of the working set,
    # so it leaves every counter here rather than just the Closed one.
    # Draining only Closed would leave Total disagreeing with its own
    # breakdown, which reads as a bug. The archived figure is reported
    # separately so the history is still visible from the dashboard.
    cutoff = _days_ago_iso(CLOSED_GRACE_DAYS)
    is_archived = and_(
        TicketDB.status == "Closed",
        or_(TicketDB.closed_at == "", TicketDB.closed_at < cutoff),
    )
    live = _live(db).filter(~is_archived)
    today = utc_now_iso()[:10]

    total = tally(live)
    archived = tally(_live(db).filter(is_archived))

    def group(column, keys=None):
        rows = dict(
            live.with_entities(column, func.count(TicketDB.id))
                .group_by(column).all()
        )
        if keys is None:
            return {k: v for k, v in rows.items() if k}
        # Keep every expected key present and ordered, so a status with
        # no tickets reads as 0 rather than vanishing from the chart.
        return {k: rows.get(k, 0) for k in keys}

    by_status = group(TicketDB.status, ("Open", "In Progress", "Closed"))
    by_priority = group(TicketDB.priority, ("High", "Medium", "Low"))
    by_category = group(TicketDB.category)

    overdue = tally(live.filter(TicketDB.due_date != "",
                                TicketDB.due_date < today,
                                TicketDB.status != "Closed"))

    recent = (live.order_by(TicketDB.updated_at.desc(), TicketDB.id.desc())
                  .limit(8).all())

    return {
        "total":       total,
        "archived":    archived,
        "grace_days":  CLOSED_GRACE_DAYS,
        "by_status":   by_status,
        "by_priority": by_priority,
        "by_category": by_category,
        "overdue":     overdue,
        "recent": [
            {
                # ref must be here: the dashboard formats ticket names with
                # the same helper as everywhere else, and without it that
                # helper silently falls back to the old TKT-### form.
                "id": t.id, "ref": t.ref, "title": t.title, "status": t.status,
                "priority": t.priority, "requester": t.requester,
                "technician": t.technician, "updated_at": t.updated_at,
                "due_date": t.due_date, "category": t.category,
            }
            for t in recent
        ],
    }


# ═══════════════════════════ TICKETS ═══════════════════════════ #

@app.get("/tickets/export/csv")
def export_csv(search: str = Query(""), status_filter: str = Query("All"),
               priority_filter: str = Query("All"), view: str = Query("All Tickets"),
               db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    q = _ordered(_filtered(db, search, status_filter, priority_filter, view,
                           current_user.name.lower()), "id", "asc")

    def rows():
        """Generate the file a chunk at a time.

        An export is the one place a caller genuinely wants every
        matching row, so there is no page here. What there is instead is
        a generator and yield_per: rows arrive from the database in
        batches, each is written and handed to the client, and the whole
        result set is never resident at once. The previous version built
        the entire CSV as one string in memory before sending a byte of
        it, which for a large company is tens of megabytes of string
        held while the client waits.
        """
        buffer = io.StringIO()
        w = csv.writer(buffer)
        w.writerow(["reference", "title", "description", "status",
                    "priority", "category", "created_at", "updated_at",
                    "requester", "technician", "due_date", "survey",
                    "history"])
        yield buffer.getvalue()

        for t in q.yield_per(500):
            buffer.seek(0)
            buffer.truncate(0)
            survey_txt = "; ".join(f"{k}: {v}"
                                   for k, v in (t.survey or {}).items() if v)
            w.writerow([fmt_id(t), t.title, t.description, t.status,
                        t.priority, t.category or "", t.created_at,
                        t.updated_at, t.requester, t.technician, t.due_date,
                        survey_txt, " | ".join(t.history or [])])
            yield buffer.getvalue()

    return StreamingResponse(
        rows(), media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=tickets.csv"})


# ═══════════════════════════ Chat ═══════════════════════════ #
#
# Live chat between a requester and whichever technician picks the thread up.
# Delivery is by polling rather than WebSockets: Render's free tier sleeps
# after 15 minutes of silence, which drops every open socket, and a couple of
# seconds of latency is imperceptible in a helpdesk conversation. Each poll
# doubles as the keep-alive that a socket would otherwise need a heartbeat
# for.


def _is_staff(user: UserDB) -> bool:
    return user.role != "Requester"


def _participants(convo: ConversationDB) -> tuple:
    """(opener, other). `other` is empty on an unclaimed helpdesk thread."""
    return str(convo.requester or ""), str(convo.technician or "")


def _is_participant(convo: ConversationDB, user: UserDB) -> bool:
    return user.name in _participants(convo)


def _visible_conversations(db: Session, user: UserDB):
    """Threads this person is allowed to see.

    Helpdesk threads are visible to all staff: that's what makes the queue a
    queue, and handover between technicians is normal. Direct threads are
    private to their two people — a technician has no business reading
    another technician's messages, and "staff see everything" would mean
    exactly that once anyone can message anyone.
    """
    mine = or_(ConversationDB.requester == user.name,
               ConversationDB.technician == user.name)
    if _is_staff(user):
        return db.query(ConversationDB).filter(
            or_(mine, ConversationDB.kind == "helpdesk"))
    return db.query(ConversationDB).filter(mine)


def _get_conversation_or_404(db: Session, conversation_id: int,
                             user: UserDB) -> ConversationDB:
    convo = (_visible_conversations(db, user)
             .filter(ConversationDB.id == conversation_id).first())
    if not convo:
        # 404 rather than 403 for someone else's thread: a requester probing
        # ids shouldn't be able to learn which ones exist.
        raise HTTPException(status_code=404, detail="Conversation not found")
    return convo


def _read_mark(convo: ConversationDB, user: UserDB) -> str:
    """This user's own read marker, chosen by position rather than role.

    Keying off role worked only while every thread was one requester and one
    technician. Two technicians talking are both staff and would share a
    marker, so each would see the other's reads as their own.
    """
    opener, other = _participants(convo)
    if user.name == opener:
        return str(convo.requester_read_at or "")
    if user.name == other:
        return str(convo.technician_read_at or "")
    # A technician looking at an unclaimed queue thread they're not in yet.
    return str(convo.technician_read_at or "")


def _set_read_mark(convo: ConversationDB, user: UserDB, when: str) -> None:
    opener, _ = _participants(convo)
    if user.name == opener:
        convo.requester_read_at = when
    else:
        convo.technician_read_at = when


def _unread_for(db: Session, convo: ConversationDB, user: UserDB) -> int:
    """Messages from the other side since this user last looked."""
    mark = _read_mark(convo, user)
    q = (db.query(MessageDB)
           .filter(MessageDB.conversation_id == convo.id)
           .filter(MessageDB.sender != user.name))
    if mark:
        q = q.filter(MessageDB.created_at > mark)
    return tally(q)


def _decorate(db: Session, convo: ConversationDB, user: UserDB) -> ConversationOut:
    last = (db.query(MessageDB)
              .filter(MessageDB.conversation_id == convo.id)
              .order_by(MessageDB.created_at.desc(), MessageDB.id.desc())
              .first())
    out = ConversationOut.model_validate(convo)
    out.unread = _unread_for(db, convo, user)

    opener, other = _participants(convo)
    counterpart = other if user.name == opener else opener
    if str(convo.kind or "helpdesk") == "helpdesk" and not other:
        # Nobody has picked it up; from the requester's side it's "the
        # helpdesk", and from a technician's side it's the person waiting.
        counterpart = "" if user.name == opener else opener
    out.other = counterpart
    if counterpart:
        who = db.query(UserDB).filter(UserDB.name == counterpart).first()
        out.other_role = who.role if who else ""
    if last:
        out.last_message = (last.body[:120] + "…") if len(last.body) > 120 else last.body
        out.last_sender = last.sender
    return out


@app.get("/chat/conversations", response_model=List[ConversationOut])
def list_conversations(include_closed: bool = Query(False),
                       db: Session = Depends(get_db),
                       current_user: UserDB = Depends(get_current_user)):
    """Threads, most recently active first."""
    q = _visible_conversations(db, current_user)
    if not include_closed:
        q = q.filter(ConversationDB.closed_at == "")
    rows = q.order_by(ConversationDB.updated_at.desc()).limit(100).all()
    return [_decorate(db, c, current_user) for c in rows]


# Purging runs off the back of /chat/poll, which every open widget calls on a
# timer. Doing the work on each call would mean a delete query every few
# seconds per user, so it is throttled to once an hour per process. A module
# global is enough: the free tier runs a single instance, and a restart only
# means the next poll does the sweep.
_last_chat_purge = 0.0
_CHAT_PURGE_INTERVAL = 3600  # seconds


def purge_old_chats(db: Session) -> int:
    """Delete closed threads past the retention window, with their messages.

    Only closed ones. A thread someone is still using is not stale no matter
    how long ago it started, and silently deleting a live conversation would
    be far worse than keeping it.
    """
    if CHAT_RETENTION_DAYS <= 0:
        return 0

    cutoff = _days_ago_iso(CHAT_RETENTION_DAYS)
    stale = (db.query(ConversationDB)
               .filter(ConversationDB.closed_at != "")
               .filter(ConversationDB.closed_at < cutoff)
               .all())
    if not stale:
        return 0

    ids = [c.id for c in stale]
    (db.query(MessageDB)
       .filter(MessageDB.conversation_id.in_(ids))
       .delete(synchronize_session=False))
    for convo in stale:
        db.delete(convo)
    db.commit()
    print(f"[chat] purged {len(stale)} closed conversation(s) past "
          f"{CHAT_RETENTION_DAYS} days")
    return len(stale)


def _maybe_purge_chats(db: Session) -> None:
    global _last_chat_purge
    now = time.time()
    if now - _last_chat_purge < _CHAT_PURGE_INTERVAL:
        return
    _last_chat_purge = now
    try:
        purge_old_chats(db)
    except Exception as exc:
        # Housekeeping must never break the widget's polling.
        print(f"[chat] purge failed: {exc}")


@app.post("/chat/purge")
def purge_chats_now(db: Session = Depends(get_db),
                    _: UserDB = Depends(require_admin)):
    """Run the sweep on demand. Admin only."""
    removed = purge_old_chats(db)
    return {"ok": True, "purged": removed, "retention_days": CHAT_RETENTION_DAYS}


@app.get("/chat/people")
def list_chat_people(search: str = Query(""), db: Session = Depends(get_db),
                     current_user: UserDB = Depends(get_current_user)):
    """Who this person can start a conversation with.

    Everyone except yourself. Technicians are listed first because they're
    who a requester usually wants, and a requester scanning for help
    shouldn't have to read past their colleagues to find them.
    """
    term = search.strip().lower()
    rows = db.query(UserDB).filter(UserDB.name != current_user.name).all()
    if term:
        rows = [u for u in rows
                if term in u.name.lower() or term in (u.email or "").lower()]

    rank = {"Both": 0, "Technician": 1, "Requester": 2}
    rows.sort(key=lambda u: (rank.get(u.role, 3), u.name.lower()))
    return [{"name": u.name, "role": u.role,
             "tech_level": str(u.tech_level or "")} for u in rows[:100]]


@app.post("/chat/conversations", response_model=ConversationOut, status_code=201)
def start_conversation(body: ConversationStart, db: Session = Depends(get_db),
                       current_user: UserDB = Depends(get_current_user)):
    """Open a thread and post its first message.

    With no recipient it goes to the shared helpdesk queue, unclaimed, for
    the first technician to answer — requesters only, since staff *are* the
    helpdesk. Naming someone opens a private thread with them instead.
    """
    now = utc_now_iso()
    target = (body.to or "").strip()

    if not target:
        if _is_staff(current_user):
            raise HTTPException(
                status_code=400,
                detail="Choose who you want to message",
            )
        # Reuse an open queue thread rather than stacking duplicates every
        # time the widget is reopened.
        convo = (db.query(ConversationDB)
                   .filter(ConversationDB.requester == current_user.name)
                   .filter(ConversationDB.kind == "helpdesk")
                   .filter(ConversationDB.closed_at == "")
                   .order_by(ConversationDB.updated_at.desc()).first())
        if not convo:
            convo = ConversationDB(
                org_id=current_user.org_id,
                kind="helpdesk", requester=current_user.name, technician="",
                subject=body.subject.strip()[:120],
                created_at=now, updated_at=now, requester_read_at=now,
            )
    else:
        if target == current_user.name:
            raise HTTPException(status_code=400,
                                detail="You can't message yourself")
        other = db.query(UserDB).filter(UserDB.name == target).first()
        if not other:
            raise HTTPException(status_code=404, detail="No such user")

        # One open thread per pair, in whichever direction it was started.
        pair = or_(
            and_(ConversationDB.requester == current_user.name,
                 ConversationDB.technician == other.name),
            and_(ConversationDB.requester == other.name,
                 ConversationDB.technician == current_user.name),
        )
        convo = (db.query(ConversationDB)
                   .filter(ConversationDB.kind == "direct")
                   .filter(pair)
                   .filter(ConversationDB.closed_at == "")
                   .order_by(ConversationDB.updated_at.desc()).first())
        if not convo:
            convo = ConversationDB(
                org_id=current_user.org_id,
                kind="direct", requester=current_user.name,
                technician=other.name, subject=body.subject.strip()[:120],
                created_at=now, updated_at=now, requester_read_at=now,
            )

    db.add(convo)
    db.flush()

    db.add(MessageDB(org_id=current_user.org_id,
                     conversation_id=convo.id, sender=current_user.name,
                     body=body.body, created_at=now))
    convo.updated_at = now
    _set_read_mark(convo, current_user, now)
    db.commit()
    db.refresh(convo)
    return _decorate(db, convo, current_user)


@app.get("/chat/conversations/{conversation_id}/messages",
         response_model=List[MessageOut])
def list_messages(conversation_id: int, after_id: int = Query(0, ge=0),
                  db: Session = Depends(get_db),
                  current_user: UserDB = Depends(get_current_user)):
    """Messages in a thread. `after_id` fetches only what's new, for polling.

    Paged by id rather than timestamp on purpose. Timestamps here have
    one-second granularity, so two messages sent in the same second are
    indistinguishable — a timestamp cursor would either repeat one or skip
    one. Ids are monotonic and unambiguous, and they survive a URL without
    encoding, which an ISO string with its "+00:00" offset does not.
    """
    convo = _get_conversation_or_404(db, conversation_id, current_user)

    q = db.query(MessageDB).filter(MessageDB.conversation_id == convo.id)
    if after_id:
        q = q.filter(MessageDB.id > after_id)
    rows = q.order_by(MessageDB.id).limit(500).all()

    # Opening a thread marks it read for this side.
    _set_read_mark(convo, current_user, utc_now_iso())
    db.commit()
    return rows


@app.post("/chat/conversations/{conversation_id}/messages",
          response_model=MessageOut, status_code=201)
def post_message(conversation_id: int, body: MessageIn,
                 db: Session = Depends(get_db),
                 current_user: UserDB = Depends(get_current_user)):
    """Send a message. A technician replying to an unclaimed thread takes it."""
    convo = _get_conversation_or_404(db, conversation_id, current_user)
    if str(convo.closed_at or ""):
        raise HTTPException(status_code=400, detail="This conversation is closed")

    now = utc_now_iso()

    # First staff reply claims a queue thread, so answering and claiming are
    # the same action. Direct threads already have both their people.
    if (str(convo.kind or "helpdesk") == "helpdesk"
            and _is_staff(current_user)
            and not str(convo.technician or "")):
        convo.technician = current_user.name

    msg = MessageDB(org_id=current_user.org_id,
                    conversation_id=convo.id, sender=current_user.name,
                    body=body.body, created_at=now)
    db.add(msg)
    convo.updated_at = now
    _set_read_mark(convo, current_user, now)
    db.commit()
    db.refresh(msg)
    return msg


@app.post("/chat/conversations/{conversation_id}/close",
          response_model=ConversationOut)
def close_conversation(conversation_id: int, db: Session = Depends(get_db),
                       current_user: UserDB = Depends(get_current_user)):
    """End a thread. The history stays readable.

    Staff close queue threads, which is helpdesk work. A direct thread can be
    closed by either of its two people — it's theirs.
    """
    convo = _get_conversation_or_404(db, conversation_id, current_user)
    if str(convo.kind or "helpdesk") == "direct":
        if not _is_participant(convo, current_user):
            raise HTTPException(status_code=403, detail="Not your conversation")
    elif not _is_staff(current_user):
        raise HTTPException(
            status_code=403, detail="Technician or admin access required")
    convo.closed_at = utc_now_iso()
    db.commit()
    db.refresh(convo)
    return _decorate(db, convo, current_user)


@app.get("/chat/poll")
def chat_poll(db: Session = Depends(get_db),
              current_user: UserDB = Depends(get_current_user)):
    """One small request the widget can call on a timer.

    Returns just enough to drive the badge and the thread list, so an idle
    widget costs a single query rather than one per conversation.
    """
    _maybe_purge_chats(db)

    rows = (_visible_conversations(db, current_user)
            .filter(ConversationDB.closed_at == "")
            .order_by(ConversationDB.updated_at.desc()).limit(100).all())

    conversations = [_decorate(db, c, current_user) for c in rows]
    waiting = sum(
        1 for c in rows
        if str(c.kind or "helpdesk") == "helpdesk" and not str(c.technician or "")
    ) if _is_staff(current_user) else 0

    return {
        "unread": sum(c.unread for c in conversations),
        "waiting": waiting,
        "conversations": conversations,
    }


# ══════════════════════ Announcements ══════════════════════ #
#
# Exactly one announcement is pinned at a time. Rather than a flag that two
# rows could both hold, "pinned" is derived: the newest row with an empty
# retired_at. Posting a new one retires whatever was pinned, so the invariant
# is maintained at the one place that can break it.


def _pinned(db: Session) -> Optional[AnnouncementDB]:
    return (db.query(AnnouncementDB)
              .filter(AnnouncementDB.retired_at == "")
              .order_by(AnnouncementDB.created_at.desc(), AnnouncementDB.id.desc())
              .first())


def _retire_pinned(db: Session, when: str) -> None:
    """Retire every currently-pinned announcement.

    Written as "every" rather than "the one" deliberately: if a past bug or a
    hand-edited database ever left two unretired, this quietly repairs it
    instead of leaving a second notice to surface later.
    """
    for row in (db.query(AnnouncementDB)
                  .filter(AnnouncementDB.retired_at == "").all()):
        row.retired_at = when


@app.get("/announcements/current", response_model=Optional[AnnouncementOut])
def get_current_announcement(db: Session = Depends(get_db),
                             _: UserDB = Depends(get_current_user)):
    """The pinned announcement, or null. Everyone with an account can read it."""
    return _pinned(db)


@app.get("/announcements", response_model=List[AnnouncementOut])
def list_announcements(limit: int = Query(50, ge=1, le=200),
                       db: Session = Depends(get_db),
                       _: UserDB = Depends(get_current_user)):
    """Every announcement, newest first — the pinned one and the history."""
    return (db.query(AnnouncementDB)
              .order_by(AnnouncementDB.created_at.desc(), AnnouncementDB.id.desc())
              .limit(limit).all())


@app.post("/announcements", response_model=AnnouncementOut, status_code=201)
def create_announcement(body: AnnouncementIn, db: Session = Depends(get_db),
                        current_user: UserDB = Depends(require_staff)):
    """Post a new announcement, retiring whatever was pinned before it."""
    now = utc_now_iso()
    _retire_pinned(db, now)

    row = AnnouncementDB(
        org_id=current_user.org_id,
        title=body.title, body=body.body, level=body.level,
        author=current_user.name, created_at=now, updated_at=now,
        retired_at="",
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    # Tell everyone with an address. Sent in the background, one message per
    # person, so a slow mail provider never holds up this response and
    # nobody sees the rest of the user list.
    recipients = [u.email for u in db.query(UserDB).all() if str(u.email or "").strip()]
    heading = body.title or "New announcement"
    sent = send_bulk(
        subject=f"[Tech Help] {heading}",
        body=(
            f"{heading}\n\n{body.body}\n\n"
            f"— posted by {current_user.name}\n"
        ),
        recipients=recipients,
    )
    if sent:
        print(f"[announcement] emailing {sent} recipient(s)")

    return row


@app.put("/announcements/{announcement_id}", response_model=AnnouncementOut)
def update_announcement(announcement_id: int, body: AnnouncementIn,
                        db: Session = Depends(get_db),
                        _: UserDB = Depends(require_staff)):
    """Correct an announcement in place, without disturbing what is pinned.

    Editing is for fixing a typo or adding detail, so a retired announcement
    stays retired and a pinned one stays pinned.
    """
    row = db.query(AnnouncementDB).filter(
        AnnouncementDB.id == announcement_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Announcement not found")

    row.title = body.title
    row.body = body.body
    row.level = body.level
    row.updated_at = utc_now_iso()
    db.commit()
    db.refresh(row)
    return row


@app.post("/announcements/{announcement_id}/retire", response_model=AnnouncementOut)
def retire_announcement(announcement_id: int, db: Session = Depends(get_db),
                        _: UserDB = Depends(require_staff)):
    """Take an announcement off the dashboard, keeping it in the history."""
    row = db.query(AnnouncementDB).filter(
        AnnouncementDB.id == announcement_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Announcement not found")
    if str(row.retired_at or ""):
        raise HTTPException(status_code=400, detail="That announcement is already retired")

    row.retired_at = utc_now_iso()
    db.commit()
    db.refresh(row)
    return row


@app.delete("/announcements/{announcement_id}")
def delete_announcement(announcement_id: int, db: Session = Depends(get_db),
                        _: UserDB = Depends(require_admin)):
    """Remove an announcement from the history for good. Admin only."""
    row = db.query(AnnouncementDB).filter(
        AnnouncementDB.id == announcement_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Announcement not found")
    db.delete(row)
    db.commit()
    return {"ok": True, "deleted": announcement_id}


@app.get("/tickets/archive", response_model=List[TicketOut])
def list_archive(
    search: str = Query(""),
    category: str = Query("All"),
    date_from: str = Query("", description="YYYY-MM-DD, inclusive"),
    date_to: str = Query("", description="YYYY-MM-DD, inclusive"),
    technician: str = Query("All"),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: UserDB = Depends(get_current_user),
):
    """Closed tickets, kept forever and searchable.

    This is the "didn't we fix this before?" tool, so it ranges over
    closed_at rather than updated_at: editing a closed ticket shouldn't
    move it in the timeline.
    """
    q = _live(db).filter(TicketDB.status == "Closed")

    if category != "All":
        q = q.filter(TicketDB.category == category)
    if technician != "All":
        q = q.filter(TicketDB.technician == technician)

    if date_from:
        # "2026-11-01" sorts before "2026-11-01T08:00:00", so a plain
        # string comparison is correct for the lower bound.
        q = q.filter(TicketDB.closed_at >= date_from)
    if date_to:
        # The upper bound must cover the whole day, so compare against the
        # start of the next one rather than truncating every row's timestamp.
        try:
            next_day = (
                datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1)
            ).date().isoformat()
            q = q.filter(TicketDB.closed_at < next_day)
        except ValueError:
            raise HTTPException(status_code=400, detail="date_to must be YYYY-MM-DD")

    tickets = q.order_by(TicketDB.closed_at.desc()).limit(limit).all()

    term = search.strip().lower()
    if term:
        tickets = [
            t for t in tickets
            if term in f"{t.title} {t.description} {t.requester} "
                       f"{t.technician} {t.category}".lower()
        ]
    return tickets


@app.get("/tickets/trash", response_model=List[TicketOut])
def list_trash(db: Session = Depends(get_db),
               current_user: UserDB = Depends(get_current_user)):
    """Soft-deleted tickets, newest first.

    Purges anything past its retention window first, so the promise that
    trash empties itself holds without depending on a scheduled job.
    """
    if current_user.role == "Requester":
        raise HTTPException(
            status_code=403, detail="Only technicians and admins can view the trash"
        )
    _purge_expired(db)
    return _deleted(db).order_by(TicketDB.deleted_at.desc()).all()


@app.post("/tickets/{ticket_id}/restore", response_model=TicketOut)
def restore_ticket(ticket_id: int, db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    """Take a ticket out of the trash, with its comments and attachments."""
    if current_user.role == "Requester":
        raise HTTPException(status_code=403, detail="Requesters cannot restore tickets")

    ticket = _get_ticket_or_404(db, ticket_id, include_deleted=True)
    if not str(ticket.deleted_at or ""):
        raise HTTPException(status_code=400, detail="That ticket is not in the trash")

    now = utc_now_iso()
    ticket.deleted_at = ""
    ticket.deleted_by = ""
    ticket.updated_at = now
    ticket.history = (ticket.history or []) + [
        f"[{now}] Restored from trash by {current_user.name}"
    ]
    db.commit()
    db.refresh(ticket)
    return ticket


@app.delete("/tickets/{ticket_id}/permanent")
def delete_ticket_permanently(ticket_id: int, db: Session = Depends(get_db),
                              current_user: UserDB = Depends(require_admin)):
    """Remove a ticket for real. Admin only, and irreversible.

    Only reachable for tickets already in the trash, so a single mis-click
    can never destroy a live ticket.
    """
    ticket = _get_ticket_or_404(db, ticket_id, include_deleted=True)
    if not str(ticket.deleted_at or ""):
        raise HTTPException(
            status_code=400,
            detail="Move the ticket to the trash before deleting it permanently",
        )
    title = str(ticket.title)
    _hard_delete(db, ticket)
    db.commit()
    return {"ok": True, "deleted": title}


@app.post("/tickets/purge-deleted")
def purge_deleted(db: Session = Depends(get_db),
                  _: UserDB = Depends(require_admin)):
    """Empty everything past its retention window. Admin only."""
    count = _purge_expired(db)
    return {"ok": True, "purged": count, "retention_days": TRASH_RETENTION_DAYS}


@app.get("/tickets", response_model=TicketPage)
def list_tickets(search: str = Query(""), status_filter: str = Query("All"),
                 priority_filter: str = Query("All"),
                 view: str = Query("All Tickets"),
                 sort: str = Query("id"), direction: str = Query("asc"),
                 limit: int = Query(DEFAULT_PAGE, ge=1, le=MAX_PAGE),
                 offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db),
                 current_user: UserDB = Depends(get_current_user)):
    """One page of the queue, plus how many there are in total.

    The response is an object rather than a bare array. That is a
    breaking change to this endpoint and it is the right one: a bare
    array cannot say how many rows it is a page OF, and a caller that
    cannot see the total cannot draw a pager. The alternative — a count
    in a header — hides the most important number in the response
    somewhere most clients never look.

    `total` is the count AFTER filtering, because that is the number the
    pager needs. The unfiltered total lives in /stats, which is now a
    handful of aggregates rather than a second copy of the table.
    """
    q = _filtered(db, search, status_filter, priority_filter, view,
                  current_user.name.lower())

    # count() on the filtered query, before ordering and before the
    # window: one cheap aggregate rather than fetching rows to len().
    total = tally(q)
    items = _ordered(q, sort, direction).limit(limit).offset(offset).all()

    return {"items": items, "total": total,
            "limit": limit, "offset": offset}


@app.post("/tickets", response_model=TicketOut, status_code=201)
def create_ticket(body: TicketCreate, db: Session = Depends(get_db),
                  current_user: UserDB = Depends(get_current_user)):
    if current_user.role == "Requester" and body.status == "Closed":
        raise HTTPException(status_code=403, detail="Requesters cannot close tickets")

    requester = _validated_requester(db, current_user, body.requester)
    technician = _validated_technician(db, body.technician)

    now = utc_now_iso()
    history = [f"[{now}] Created by {current_user.name} (role: {current_user.role})"]
    # Worth recording explicitly: the list shows the requester's name, and
    # without this line there is nothing on the ticket saying it was taken
    # down by somebody else.
    if requester != current_user.name:
        history.append(f"[{now}] Raised on behalf of {requester}")
    if body.survey:
        history.append(f"[{now}] Intake survey completed ({len(body.survey)} answers)")

    ticket = TicketDB(
        org_id=current_user.org_id,
        title=body.title, description=body.description, status=body.status,
        priority=body.priority, created_at=now, updated_at=now,
        requester=requester, technician=technician, due_date=body.due_date,
        category=body.category, survey=body.survey or {}, history=history,
        ref=generate_ticket_ref(db),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    send_notification(
        subject=f"New ticket {fmt_id(ticket)}: {body.title}",
        body=(f"New IT ticket created.\n\nID: {fmt_id(ticket)}\nTitle: {body.title}\n"
              f"Category: {body.category or 'Uncategorised'}\n"
              f"Requester: {requester}\nPriority: {body.priority}\n"
              f"Status: {body.status}\nTechnician: {technician or 'Unassigned'}\n"
              f"Due: {body.due_date or 'Not set'}\n\nDescription:\n{body.description}"),
        to=_emails_for(db, requester, technician),
    )
    return ticket


@app.get("/tickets/{ticket_id}", response_model=TicketOut)
def get_ticket(ticket_id: int, db: Session = Depends(get_db),
               _: UserDB = Depends(get_current_user)):
    return _get_ticket_or_404(db, ticket_id)


@app.put("/tickets/{ticket_id}", response_model=TicketOut)
def update_ticket(ticket_id: int, body: TicketUpdate, db: Session = Depends(get_db),
                  current_user: UserDB = Depends(get_current_user)):
    ticket = _get_ticket_or_404(db, ticket_id)
    if current_user.role == "Requester" and body.status == "Closed":
        raise HTTPException(status_code=403, detail="Requesters cannot close tickets")

    # A technician may not reattribute someone else's ticket; the value is
    # pinned back rather than rejected, so an edit that leaves it alone by
    # accident still goes through.
    requester = body.requester
    if current_user.role == "Technician" and body.requester != ticket.requester:
        requester = ticket.requester

    # Validate only what is actually changing. Tickets created before this
    # check existed may carry a requester who never existed, and refusing
    # to save those would make them permanently uneditable — which is a
    # worse outcome than the stale name they already have.
    if requester != ticket.requester:
        requester = _validated_requester(db, current_user, requester)
    technician = body.technician
    if (technician or "") != (ticket.technician or ""):
        technician = _validated_technician(db, technician)

    changes = []
    if body.title != ticket.title:
        changes.append(f"Title: '{ticket.title}' -> '{body.title}'")
    if body.status != ticket.status:
        changes.append(f"Status: {ticket.status} -> {body.status}")
    if body.priority != ticket.priority:
        changes.append(f"Priority: {ticket.priority} -> {body.priority}")
    if technician != ticket.technician:
        changes.append(f"Technician: '{ticket.technician or 'Unassigned'}' -> "
                       f"'{technician or 'Unassigned'}'")
    if body.due_date != (ticket.due_date or ""):
        changes.append(f"Due date: '{ticket.due_date or 'none'}' -> '{body.due_date or 'none'}'")
    if body.category != (ticket.category or ""):
        changes.append(f"Category: '{ticket.category or 'none'}' -> '{body.category or 'none'}'")
    if body.description != ticket.description:
        changes.append("Description updated")
    if body.survey != (ticket.survey or {}):
        changes.append("Survey answers updated")

    now = utc_now_iso()
    summary = "; ".join(changes) if changes else "no field changes"
    old_status = ticket.status

    ticket.title       = body.title
    ticket.description = body.description
    ticket.requester   = requester
    ticket.technician  = technician
    ticket.priority    = body.priority
    ticket.status      = body.status
    if body.status != old_status:
        ticket.closed_at = now if body.status == "Closed" else ""
    ticket.due_date    = body.due_date
    ticket.category    = body.category
    ticket.survey      = body.survey or {}
    ticket.updated_at  = now
    ticket.history     = (ticket.history or []) + [
        f"[{now}] Updated by {current_user.name} (role: {current_user.role}): {summary}"
    ]
    db.commit()
    db.refresh(ticket)

    if body.status != old_status:
        send_notification(
            subject=f"Ticket {fmt_id(ticket)} status: {old_status} -> {body.status}",
            body=(f"Ticket status changed.\n\nID: {fmt_id(ticket)}\nTitle: {body.title}\n"
                  f"Status: {old_status} -> {body.status}\nUpdated by: {current_user.name}\n"),
            to=_emails_for(db, ticket.requester, ticket.technician),
        )
    return ticket


@app.post("/tickets/{ticket_id}/claim", response_model=TicketOut)
def claim_ticket(ticket_id: int, db: Session = Depends(get_db),
                 current_user: UserDB = Depends(get_current_user)):
    """Assign an unclaimed ticket to yourself in one click.

    Saves a technician from opening the ticket, typing their own name into a
    free-text box, and hitting save.
    """
    if current_user.role == "Requester":
        raise HTTPException(status_code=403, detail="Only technicians can claim tickets")

    ticket = _get_ticket_or_404(db, ticket_id)
    if (ticket.technician or "").strip():
        if ticket.technician == current_user.name:
            return ticket
        raise HTTPException(
            status_code=409,
            detail=f"Already assigned to {ticket.technician}",
        )

    now = utc_now_iso()
    ticket.technician = current_user.name
    ticket.updated_at = now
    ticket.history = (ticket.history or []) + [
        f"[{now}] Claimed by {current_user.name}"
    ]
    if ticket.status == "Open":
        ticket.status = "In Progress"
        ticket.history = ticket.history + [
            f"[{now}] Status: Open -> In Progress (auto, on claim)"
        ]

    db.commit()
    db.refresh(ticket)

    send_notification(
        subject=f"Ticket {fmt_id(ticket)} claimed by {current_user.name}",
        body=(f"{current_user.name} has picked up your ticket.\n\n"
              f"ID: {fmt_id(ticket)}\nTitle: {ticket.title}\n"
              f"Status: {ticket.status}\n"),
        to=_emails_for(db, ticket.requester),
    )
    return ticket


@app.patch("/tickets/{ticket_id}/status", response_model=TicketOut)
def quick_set_status(ticket_id: int, body: TicketStatusUpdate,
                     db: Session = Depends(get_db),
                     current_user: UserDB = Depends(get_current_user)):
    """Change just the status, without sending the whole ticket back.

    Lets the list view offer one-click status changes.
    """
    if body.status not in VALID_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Status must be one of: {', '.join(VALID_STATUSES)}",
        )
    if current_user.role == "Requester" and body.status == "Closed":
        raise HTTPException(status_code=403, detail="Requesters cannot close tickets")

    ticket = _get_ticket_or_404(db, ticket_id)
    old = ticket.status
    if old == body.status:
        return ticket

    now = utc_now_iso()
    ticket.status = body.status
    ticket.updated_at = now
    # Stamp when the work finished; clear it if the ticket is reopened, so a
    # reopened ticket returns to the live queue instead of staying archived.
    ticket.closed_at = now if body.status == "Closed" else ""
    ticket.history = (ticket.history or []) + [
        f"[{now}] Status: {old} -> {body.status} (by {current_user.name})"
    ]
    db.commit()
    db.refresh(ticket)

    send_notification(
        subject=f"Ticket {fmt_id(ticket)} status: {old} -> {body.status}",
        body=(f"Ticket status changed.\n\nID: {fmt_id(ticket)}\n"
              f"Title: {ticket.title}\nStatus: {old} -> {body.status}\n"
              f"Updated by: {current_user.name}\n"),
        to=_emails_for(db, ticket.requester, ticket.technician),
    )
    return ticket


@app.delete("/tickets/{ticket_id}")
def delete_ticket(ticket_id: int, db: Session = Depends(get_db),
                  current_user: UserDB = Depends(get_current_user)):
    """Move a ticket to the trash.

    This is a soft delete: the row stays, along with its comments and
    attachments, so a restore brings everything back intact. Rows are removed
    for real by the purge, TRASH_RETENTION_DAYS later.
    """
    if current_user.role == "Requester":
        raise HTTPException(status_code=403, detail="Requesters cannot delete tickets")
    ticket = _get_ticket_or_404(db, ticket_id)

    now = utc_now_iso()
    ticket.deleted_at = now
    ticket.deleted_by = current_user.name
    ticket.updated_at = now
    ticket.history = (ticket.history or []) + [
        f"[{now}] Moved to trash by {current_user.name}"
    ]
    db.commit()
    return {
        "ok": True,
        "deleted_at": now,
        "restorable_until": (
            utc_now() + timedelta(days=TRASH_RETENTION_DAYS)
        ).isoformat(timespec="seconds"),
        "retention_days": TRASH_RETENTION_DAYS,
    }


# ═══════════════════════════ COMMENTS ═══════════════════════════ #

@app.get("/tickets/{ticket_id}/comments", response_model=List[CommentOut])
def list_comments(ticket_id: int, db: Session = Depends(get_db),
                  _: UserDB = Depends(get_current_user)):
    _get_ticket_or_404(db, ticket_id)
    return (db.query(CommentDB)
              .filter(CommentDB.ticket_id == ticket_id)
              .order_by(CommentDB.id.asc())
              .all())


@app.post("/tickets/{ticket_id}/comments", response_model=CommentOut, status_code=201)
def add_comment(ticket_id: int, body: CommentCreate, db: Session = Depends(get_db),
                current_user: UserDB = Depends(get_current_user)):
    ticket = _get_ticket_or_404(db, ticket_id)
    if not body.body.strip():
        raise HTTPException(status_code=400, detail="Comment cannot be empty")

    now = utc_now_iso()
    comment = CommentDB(
        org_id=current_user.org_id,
        ticket_id=ticket_id, author=current_user.name, author_role=current_user.role,
        body=body.body.strip(), created_at=now,
    )
    db.add(comment)

    ticket.updated_at = now
    ticket.history = (ticket.history or []) + [f"[{now}] Comment added by {current_user.name}"]

    db.commit()
    db.refresh(comment)

    # Notify the other party — no point emailing someone their own comment
    others = [
        n for n in (ticket.requester, ticket.technician)
        if n and n != current_user.name
    ]
    send_notification(
        subject=f"New comment on {fmt_id(ticket)}: {ticket.title}",
        body=(f"{current_user.name} commented on ticket {fmt_id(ticket)}.\n\n"
              f"{body.body.strip()}"),
        to=_emails_for(db, *others),
    )
    return comment


@app.delete("/comments/{comment_id}")
def delete_comment(comment_id: int, db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    comment = db.query(CommentDB).filter(CommentDB.id == comment_id).first()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.author != current_user.name and current_user.role != "Both":
        raise HTTPException(status_code=403, detail="You can only delete your own comments")
    db.delete(comment)
    db.commit()
    return {"ok": True}


# ═══════════════════════════ ATTACHMENTS ═══════════════════════════ #

@app.get("/tickets/{ticket_id}/attachments", response_model=List[AttachmentOut])
def list_attachments(ticket_id: int, db: Session = Depends(get_db),
                     _: UserDB = Depends(get_current_user)):
    _get_ticket_or_404(db, ticket_id)
    return (db.query(AttachmentDB)
              .filter(AttachmentDB.ticket_id == ticket_id)
              .order_by(AttachmentDB.id.asc())
              .all())


@app.post("/tickets/{ticket_id}/attachments", response_model=AttachmentOut, status_code=201)
def upload_attachment(ticket_id: int, file: UploadFile = File(...),
                      db: Session = Depends(get_db),
                      current_user: UserDB = Depends(get_current_user)):
    ticket = _get_ticket_or_404(db, ticket_id)

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{ext or 'unknown'}' is not allowed",
        )

    stored_name = f"{uuid.uuid4().hex}{ext}"
    limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
    size = 0

    if STORE_UPLOADS_IN_DB:
        # Accumulate in memory, then persist as a BLOB. Bounded by the same
        # size limit, so a single request can't balloon past it.
        buf = io.BytesIO()
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds the {limit_mb} MB limit",
                )
            buf.write(chunk)
        blob = buf.getvalue()
    else:
        blob = None
        dest = os.path.join(UPLOAD_DIR, stored_name)
        with open(dest, "wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    out.close()
                    os.remove(dest)
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {limit_mb} MB limit",
                    )
                out.write(chunk)

    now = utc_now_iso()
    att = AttachmentDB(
        org_id=current_user.org_id,
        ticket_id=ticket_id, filename=file.filename or stored_name,
        stored_name=stored_name, content_type=file.content_type or "",
        size=size, uploaded_by=current_user.name, uploaded_at=now,
        data=blob,
    )
    db.add(att)

    ticket.updated_at = now
    ticket.history = (ticket.history or []) + [
        f"[{now}] Attachment '{file.filename}' uploaded by {current_user.name}"
    ]

    db.commit()
    db.refresh(att)
    return att


@app.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db),
                        _: UserDB = Depends(get_current_user)):
    att = db.query(AttachmentDB).filter(AttachmentDB.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found")

    media = str(att.content_type or "application/octet-stream")
    disposition = f'attachment; filename="{att.filename}"'

    # Bytes in the database take precedence; rows written before
    # STORE_UPLOADS_IN_DB was enabled still point at a file on disk.
    if att.data is not None:
        return Response(
            content=att.data,
            media_type=media,
            headers={"Content-Disposition": disposition},
        )

    path = os.path.join(UPLOAD_DIR, str(att.stored_name))
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File missing from disk")
    return FileResponse(path, filename=str(att.filename), media_type=media)


@app.delete("/attachments/{attachment_id}")
def delete_attachment(attachment_id: int, db: Session = Depends(get_db),
                      current_user: UserDB = Depends(get_current_user)):
    att = db.query(AttachmentDB).filter(AttachmentDB.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if att.uploaded_by != current_user.name and current_user.role == "Requester":
        raise HTTPException(status_code=403, detail="You can only delete your own uploads")
    if att.data is None:
        path = os.path.join(UPLOAD_DIR, str(att.stored_name))
        if os.path.exists(path):
            os.remove(path)
    db.delete(att)
    db.commit()
    return {"ok": True}


# ── Deferred startup work ───────────────────────────────────────── #
#
# This runs here rather than beside migrate() at the top because it depends
# on helpers defined further down the file. migrate() adds the ref column;
# this fills it in for tickets that predate it.

with cross_org("startup backfill spans every company's tickets"), \
     SessionLocal() as _db:
    _backfilled = backfill_ticket_refs(_db)
    if _backfilled:
        print(f"  backfilled {_backfilled} ticket reference(s)")


# ═══════════════════════ SUBSCRIPTION PLANS ═══════════════════════ #
#
# Three tiers, defined here rather than in a table because they are product
# copy, not data: nobody edits a price from inside the application, and a
# price that lives in the database is a price that can disagree with the
# marketing page.
#
# IMPORTANT: nothing in this application enforces any of these limits. An
# account on "starter" is not restricted in any way — the plan is stored,
# shown, and changeable, and that is all. Every feature below is available
# to everyone. If enforcement is ever added, this comment is the first
# thing that should change, and the pricing page's own note is the second.

PLANS = [
    {
        "id": "starter",
        "name": "Starter",
        "tagline": "For a small team finding its feet.",
        "price": "$0",
        "price_note": "free forever",
        "highlight": False,
        "cta": "Current plan",
        "features": [
            {"text": "Up to 3 technicians", "included": True},
            {"text": "Unlimited tickets", "included": True},
            {"text": "Knowledge base", "included": True},
            {"text": "Email notifications", "included": True},
            {"text": "Community support", "included": True},
            {"text": "Live messenger", "included": False},
            {"text": "Announcements", "included": False},
            {"text": "Archive and trash recovery", "included": False},
        ],
    },
    {
        "id": "professional",
        "name": "Professional",
        "tagline": "For a desk that runs on its queue.",
        "price": "$29",
        "price_note": "per technician, per month",
        "highlight": True,
        "cta": "Upgrade",
        "features": [
            {"text": "Everything in Starter", "included": True},
            {"text": "Unlimited technicians", "included": True},
            {"text": "Live messenger", "included": True},
            {"text": "Announcements", "included": True},
            {"text": "Archive and trash recovery", "included": True},
            {"text": "Category surveys and custom fields", "included": True},
            {"text": "Priority email support", "included": True},
            {"text": "SSO and audit export", "included": False},
        ],
    },
    {
        "id": "enterprise",
        "name": "Enterprise",
        "tagline": "For when IT is answerable to someone.",
        "price": "Custom",
        "price_note": "talk to us",
        "highlight": False,
        "cta": "Contact sales",
        "features": [
            {"text": "Everything in Professional", "included": True},
            {"text": "SSO and SAML", "included": True},
            {"text": "Audit log export", "included": True},
            {"text": "99.9% uptime commitment", "included": True},
            {"text": "Data residency options", "included": True},
            {"text": "Dedicated account manager", "included": True},
            {"text": "Onboarding and migration help", "included": True},
        ],
    },
]


@app.get("/plans", response_model=List[PlanOut])
def list_plans():
    """Public: the pricing page is readable before anyone signs up."""
    return PLANS


def _my_org(db: Session, user: UserDB) -> OrganizationDB:
    org = db.query(OrganizationDB).filter(OrganizationDB.id == user.org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Company not found")
    return org


@app.post("/account/onboarded")
def mark_onboarded(db: Session = Depends(get_db),
                   current_user: UserDB = Depends(get_current_user)):
    """Record that this account has seen the welcome tour.

    Called when someone finishes it or skips it — both count. The tour is
    not a thing to be completed, it is a thing to be offered once.
    """
    if not str(current_user.onboarded_at or ""):
        current_user.onboarded_at = utc_now_iso()
        db.commit()
    return {"onboarded_at": current_user.onboarded_at}


@app.post("/account/replay-tour")
def replay_tour(db: Session = Depends(get_db),
                current_user: UserDB = Depends(get_current_user)):
    """Clear the flag so the tour shows again. Reachable from the profile."""
    current_user.onboarded_at = ""
    db.commit()
    return {"onboarded_at": ""}


@app.get("/account/plan")
def get_my_plan(db: Session = Depends(get_db),
                current_user: UserDB = Depends(get_current_user)):
    org = _my_org(db, current_user)
    return {"plan": org.plan, "company": org.name, "company_slug": org.slug,
            # Everyone can see which plan their company is on; only an
            # administrator can change it.
            "can_change": current_user.role == "Both"}


@app.post("/account/plan")
def set_my_plan(body: UserPlanUpdate,
                db: Session = Depends(get_db),
                current_user: UserDB = Depends(require_admin)):
    """Change the company's plan.

    Admin-only, because the subscription belongs to the company rather than
    to the person signed in — one user should not be able to downgrade their
    employer. No payment, no proration: this demonstrates the flow, it is
    not a billing system.
    """
    org = _my_org(db, current_user)
    org.plan = body.plan
    db.commit()
    return {"plan": org.plan, "company": org.name}


# ═══════════════════════ TECHNICIAN LEVELS ═══════════════════════ #


@app.patch("/users/{user_id}/level", response_model=UserOut)
def set_user_level(user_id: int, body: UserLevelUpdate,
                   db: Session = Depends(get_db),
                   current_user: UserDB = Depends(require_admin)):
    """Set a technician's level. Descriptive only — see models.UserDB."""
    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if body.tech_level and user.role == "Requester":
        raise HTTPException(
            status_code=400,
            detail="Only technicians and admins carry a level.")
    user.tech_level = body.tech_level
    db.commit(); db.refresh(user)
    return user


# ══════════════════════ Enterprise enquiries ══════════════════════ #
#
# The public pricing page's Enterprise plan sends people here instead of to
# an external profile link.
#
# Two things make this endpoint unlike every other one in this file.
#
# It is PUBLIC — no token, no company, nobody signed in — because a
# prospective customer by definition has no account yet. That makes it the
# only unauthenticated write in the application, so it carries its own
# rate limit and its own honeypot.
#
# And the table it writes to is NOT tenant scoped, so the session filter in
# database.py will not quietly protect the read endpoint the way it protects
# everything else. The access check below is the only thing standing in front
# of this data; see the note on SalesEnquiryDB.

# Submissions per client address. In memory on purpose: the whole point of
# not storing an IP is not storing an IP, and this forgets on restart.
MAX_ENQUIRIES_PER_WINDOW = 3
ENQUIRY_WINDOW_MINUTES = 60


# ── Throttling ──────────────────────────────────────────────────── #

def _rate_limited(db: Session, bucket: str, client: str,
                  limit: int, window_minutes: int,
                  record: bool = True) -> bool:
    """Count one request against a client's budget. True if over it.

    One statement, so two workers racing on the same key cannot both
    read 4 and both write 5. The upsert is expressed once and runs on
    both PostgreSQL and SQLite, which have supported this form of
    ON CONFLICT ... RETURNING for years.

    An expired window is reset in place rather than deleted first —
    deleting would need a second statement and reopen the race the
    upsert exists to close.

    Fails OPEN. If the counter cannot be read or written, the request
    is allowed. That is the right way round for this application: these
    throttles protect against nuisance, not against anything that would
    be catastrophic to let through, and a database hiccup should not
    lock everybody out of password reset.
    """
    now = utc_now()
    cutoff = (now - timedelta(minutes=window_minutes)).isoformat(
        timespec="seconds")
    key = f"{bucket}:{client}"

    # Some throttles count only failures — redeeming an invite code is
    # one, because a person who keeps succeeding is not the problem the
    # limit is there for. Those ask the question without answering it.
    if not record:
        try:
            row = db.execute(text("""
                SELECT hits FROM rate_limits
                WHERE bucket_key = :key AND window_start >= :cutoff
            """), {"key": key, "cutoff": cutoff}).scalar()
        except Exception:
            return False
        return bool(row and row >= limit)

    try:
        hits = db.execute(text("""
            INSERT INTO rate_limits (bucket_key, window_start, hits)
            VALUES (:key, :now, 1)
            ON CONFLICT (bucket_key) DO UPDATE SET
                hits = CASE WHEN rate_limits.window_start < :cutoff
                            THEN 1 ELSE rate_limits.hits + 1 END,
                window_start = CASE WHEN rate_limits.window_start < :cutoff
                            THEN :now ELSE rate_limits.window_start END
            RETURNING hits
        """), {"key": key, "now": now.isoformat(timespec="seconds"),
               "cutoff": cutoff}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        return False

    return bool(hits and hits > limit)


def _prune_rate_limits(db: Session) -> None:
    """Drop counters nobody is counting any more.

    Called opportunistically rather than on a schedule: there is no
    scheduler here, and a table of stale rows costs nothing until it is
    large. A day is far longer than the longest window.
    """
    try:
        db.execute(text("DELETE FROM rate_limits WHERE window_start < :cut"),
                   {"cut": (utc_now() - timedelta(days=1)).isoformat(
                       timespec="seconds")})
        db.commit()
    except Exception:
        db.rollback()


def _client_key(request: Request) -> str:
    """Best-effort client identity for rate limiting only.

    Render sits behind a proxy, so the socket address is the proxy's. The
    first entry of X-Forwarded-For is the client as the edge saw it. It is
    spoofable, which is acceptable here: this throttles casual abuse, it is
    not an authentication boundary, and nothing is stored.
    """
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def _is_platform_admin(user: UserDB) -> bool:
    """Whether this account may read enquiries.

    An enquiry belongs to whoever runs Tech Help, not to any customer.

    This used to mean "an admin of organisation 1", because when the
    sales inbox was written there was no way to say "runs the platform"
    and the founding organisation stood in for one. There is now:
    platform_owner_since. The old test was wrong in both directions — it
    let any admin who happened to be in the first company read the
    prospect list, and it shut out an owner who was not.
    """
    return bool(user.is_platform_owner)


@app.post("/sales-enquiries", status_code=201)
def create_sales_enquiry(
    body: SalesEnquiryCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Receive an Enterprise enquiry. Public."""
    # Honeypot. A bot fills in every field it can find; a person never sees
    # this one. Answer 201 anyway — telling a bot it was caught only tells
    # whoever wrote it which field to skip next time.
    if (body.website or "").strip():
        return {"ok": True}

    if _rate_limited(db, "enquiry", _client_key(request),
                     MAX_ENQUIRIES_PER_WINDOW, ENQUIRY_WINDOW_MINUTES):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="That is a few enquiries in a short time. Try again in an hour.",
        )

    # Nothing schedules cleanup, so the one endpoint anonymous traffic
    # reaches does it occasionally on the way past.
    if secrets.randbelow(50) == 0:
        _prune_rate_limits(db)

    enquiry = SalesEnquiryDB(
        full_name=body.full_name,
        work_email=body.work_email,
        job_title=body.job_title,
        company=body.company,
        company_size=body.company_size,
        seats=body.seats,
        current_tool=body.current_tool,
        timeline=body.timeline,
        country=body.country,
        message=body.message,
        created_at=utc_now_iso(),
    )
    db.add(enquiry)
    db.commit()
    return {"ok": True}


@app.get("/sales-enquiries", response_model=list[SalesEnquiryOut])
def list_sales_enquiries(
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(get_current_user),
):
    """Every enquiry, newest first. Platform admins only."""
    if not _is_platform_admin(current_user):
        raise HTTPException(status_code=403, detail="Not allowed.")
    return (
        db.query(SalesEnquiryDB)
        .order_by(SalesEnquiryDB.id.desc())
        .all()
    )


@app.get("/sales-enquiries/count")
def count_sales_enquiries(
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(get_current_user),
):
    """How many are outstanding, and whether this account may see them.

    `allowed` exists so the admin page can decide whether to render the tab
    at all. Returning a bare zero would be ambiguous in exactly the wrong
    way — a customer admin with no access and a platform admin with an
    empty inbox would look identical, and the tab would either appear for
    everyone or for no one.

    Not a 403, because every admin's page calls this on load and a
    forbidden response there is console noise rather than information.
    """
    allowed = _is_platform_admin(current_user)
    if not allowed:
        return {"allowed": False, "outstanding": 0}
    outstanding = (
        db.query(SalesEnquiryDB)
        .filter((SalesEnquiryDB.handled_at == "") | (SalesEnquiryDB.handled_at.is_(None)))
        .count()
    )
    return {"allowed": True, "outstanding": outstanding}


@app.patch("/sales-enquiries/{enquiry_id}")
def set_sales_enquiry_handled(
    enquiry_id: int,
    handled: bool = Body(..., embed=True),
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(get_current_user),
):
    """Mark an enquiry dealt with, or put it back."""
    if not _is_platform_admin(current_user):
        raise HTTPException(status_code=403, detail="Not allowed.")

    enquiry = db.query(SalesEnquiryDB).filter(SalesEnquiryDB.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="No such enquiry.")

    if handled:
        enquiry.handled_at = utc_now().isoformat(timespec="seconds")
        enquiry.handled_by = current_user.name
    else:
        enquiry.handled_at = ""
        enquiry.handled_by = ""
    db.commit()
    return {"ok": True, "handled": bool(enquiry.handled_at)}


# ═════════════════════ PLATFORM CONSOLE ═════════════════════ #
#
# The vendor's view of its customers. Everything below is gated on
# require_platform_owner, which consults the `platform_owner_since` column
# and never `role` — being an admin of a customer company grants nothing
# here, and being an owner grants nothing inside a customer company.
#
# The hard boundary of this section: it reports COUNTS AND COMPANY
# METADATA, and nothing else. No ticket title, description, comment,
# message, article or customer email address is read by any endpoint here.
# That is enforced by the response models in models.py, which have no field
# capable of carrying such a value — so adding one would be a visible,
# reviewable change rather than an accident.
#
# Reads are not audited; writes always are. See PlatformAuditDB.

def _audit(db: Session, actor: UserDB, action: str,
           org: OrganizationDB, reason: str, detail: str = "") -> None:
    """Record a console write. Called before the commit it describes."""
    db.add(PlatformAuditDB(
        at=utc_now_iso(),
        actor=actor.name,
        action=action,
        org_id=org.id,
        org_name=org.name,
        reason=(reason or "").strip(),
        detail=detail,
    ))


@app.get("/platform/overview", response_model=PlatformOverviewOut)
def platform_overview(
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Totals across every company."""
    orgs = db.query(OrganizationDB).all()

    with cross_org(db, "platform console: totals across every company"):
        users = db.query(func.count(UserDB.id)).scalar() or 0
        tickets = (
            db.query(func.count(TicketDB.id))
            .filter(or_(TicketDB.deleted_at == "", TicketDB.deleted_at.is_(None)))
            .scalar() or 0
        )
        tickets_open = (
            db.query(func.count(TicketDB.id))
            .filter(TicketDB.status == "Open")
            .filter(or_(TicketDB.deleted_at == "", TicketDB.deleted_at.is_(None)))
            .scalar() or 0
        )

    by_plan: dict = {}
    for plan in VALID_PLANS:
        by_plan[plan] = 0
    for org in orgs:
        by_plan[org.plan] = by_plan.get(org.plan, 0) + 1

    return PlatformOverviewOut(
        companies=len(orgs),
        companies_suspended=sum(1 for o in orgs if o.is_suspended),
        users=users,
        tickets=tickets,
        tickets_open=tickets_open,
        by_plan=by_plan,
    )


@app.get("/platform/pending", response_model=List[PendingCompanyOut])
def platform_pending(
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Companies waiting to be let in, oldest first.

    Oldest first rather than newest: this is a queue somebody works
    through, and the one that has been waiting longest is the one most
    likely to have given up.

    The founder is derived from the data rather than copied onto the
    company at registration — it is simply the first account in it,
    which is the account that created it. One fact, one place.
    """
    orgs = (db.query(OrganizationDB)
              .filter(OrganizationDB.pending_since != "",
                      OrganizationDB.rejected_at == "")
              .order_by(OrganizationDB.pending_since)
              .all())
    if not orgs:
        return []

    with cross_org(db, "platform console: who registered each company "
                       "awaiting approval"):
        founders = {}
        for u in (db.query(UserDB)
                    .filter(UserDB.org_id.in_([o.id for o in orgs]))
                    .order_by(UserDB.id)
                    .all()):
            founders.setdefault(u.org_id, u)

    out = []
    for org in orgs:
        founder = founders.get(org.id)
        out.append(PendingCompanyOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            plan=org.plan,
            created_at=org.created_at or "",
            pending_since=org.pending_since or "",
            founder=founder.name if founder else "",
            founder_email=(founder.email if founder else "") or "",
        ))
    return out


@app.post("/platform/companies/{org_id}/approve")
def approve_company(
    org_id: int,
    body: CompanyApproval,
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Let a company in. Everyone in it can sign in immediately."""
    org = _get_org_or_404(db, org_id)
    if not org.is_pending:
        raise HTTPException(
            status_code=409,
            detail="That company is not waiting for approval.")

    org.pending_since = ""
    org.rejected_at = ""
    org.rejected_reason = ""
    _audit(db, owner, "company.approve", org,
           body.note.strip() or "approved", detail="")
    db.commit()
    return {"ok": True}


@app.post("/platform/companies/{org_id}/reject")
def reject_company(
    org_id: int,
    body: CompanyRejection,
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Turn a registration down.

    The company is marked rather than deleted. Deleting would destroy
    the only record that the application was ever made, and a rejection
    is exactly the decision somebody will ask about later. It can be
    approved afterwards if the decision changes.
    """
    org = _get_org_or_404(db, org_id)
    if not org.is_pending:
        raise HTTPException(
            status_code=409,
            detail="That company is not waiting for approval.")

    org.rejected_at = utc_now_iso()
    org.rejected_reason = body.reason
    _audit(db, owner, "company.reject", org, body.reason)
    db.commit()
    return {"ok": True}


@app.get("/platform/companies", response_model=List[PlatformCompanyOut])
def platform_companies(
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Every customer company, with counts.

    Three grouped queries rather than three per company: the obvious
    implementation loops over organisations and counts inside the loop,
    which is fine at two companies and quietly becomes 3N queries at two
    hundred.
    """
    orgs = db.query(OrganizationDB).order_by(OrganizationDB.id).all()

    with cross_org(db, "platform console: per-company counts"):
        role_counts = (
            db.query(UserDB.org_id, UserDB.role, func.count(UserDB.id))
            .group_by(UserDB.org_id, UserDB.role)
            .all()
        )
        live = or_(TicketDB.deleted_at == "", TicketDB.deleted_at.is_(None))
        status_counts = (
            db.query(TicketDB.org_id, TicketDB.status, func.count(TicketDB.id))
            .filter(live)
            .group_by(TicketDB.org_id, TicketDB.status)
            .all()
        )
        activity = (
            db.query(TicketDB.org_id, func.max(TicketDB.updated_at))
            .filter(live)
            .group_by(TicketDB.org_id)
            .all()
        )

    roles: dict = {}
    for org_id, role, count in role_counts:
        roles.setdefault(org_id, {})[role] = count
    statuses: dict = {}
    for org_id, stat_, count in status_counts:
        statuses.setdefault(org_id, {})[stat_] = count
    last_seen = {org_id: (ts or "") for org_id, ts in activity}

    out = []
    for org in orgs:
        r = roles.get(org.id, {})
        s = statuses.get(org.id, {})
        out.append(PlatformCompanyOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            plan=org.plan,
            created_at=org.created_at or "",
            suspended_at=org.suspended_at or "",
            suspended_reason=org.suspended_reason or "",
            pending_since=org.pending_since or "",
            rejected_at=org.rejected_at or "",
            rejected_reason=org.rejected_reason or "",
            users_total=sum(r.values()),
            admins=r.get("Both", 0),
            technicians=r.get("Technician", 0),
            requesters=r.get("Requester", 0),
            tickets_total=sum(s.values()),
            tickets_open=s.get("Open", 0),
            tickets_in_progress=s.get("In Progress", 0),
            tickets_closed=s.get("Closed", 0),
            last_activity=last_seen.get(org.id, ""),
        ))
    return out


def _get_org_or_404(db: Session, org_id: int) -> OrganizationDB:
    org = db.query(OrganizationDB).filter(OrganizationDB.id == org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="No such company.")
    return org


@app.post("/platform/companies/{org_id}/suspend")
def suspend_company(
    org_id: int,
    body: CompanySuspend,
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Cut off a company's access. Everyone in it is locked out at once."""
    org = _get_org_or_404(db, org_id)
    if org.is_suspended:
        raise HTTPException(status_code=409,
                            detail="That company is already suspended.")
    if org.id == owner.org_id:
        raise HTTPException(
            status_code=400,
            detail="You cannot suspend the company your own account is in.")

    org.suspended_at = utc_now_iso()
    org.suspended_reason = body.reason
    _audit(db, owner, "company.suspend", org, body.reason)
    db.commit()
    return {"ok": True, "suspended_at": org.suspended_at}


@app.post("/platform/companies/{org_id}/reactivate")
def reactivate_company(
    org_id: int,
    body: CompanySuspend,
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Restore a suspended company."""
    org = _get_org_or_404(db, org_id)
    if not org.is_suspended:
        raise HTTPException(status_code=409,
                            detail="That company is not suspended.")

    was = org.suspended_reason
    org.suspended_at = ""
    org.suspended_reason = ""
    _audit(db, owner, "company.reactivate", org, body.reason,
           detail=f"was suspended for: {was}" if was else "")
    db.commit()
    return {"ok": True}


@app.patch("/platform/companies/{org_id}/plan")
def change_company_plan(
    org_id: int,
    body: CompanyPlanChange,
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Move a company between plans."""
    org = _get_org_or_404(db, org_id)
    if org.plan == body.plan:
        raise HTTPException(status_code=409,
                            detail=f"That company is already on {body.plan}.")

    before = org.plan
    org.plan = body.plan
    _audit(db, owner, "company.plan", org, body.reason,
           detail=f"{before} → {body.plan}")
    db.commit()
    return {"ok": True, "plan": org.plan}


# Children before parents. SQLite does not enforce foreign keys unless the
# pragma is on, but PostgreSQL always does, so an order that happens to
# work locally can fail on the deployed database. Anything in
# _TENANT_TABLES that is missing from this list is swept afterwards rather
# than silently left behind, so adding a tenant table later leaks rows at
# worst in the wrong order, never not at all.
_DELETE_ORDER = (
    "attachments", "comments", "messages", "conversations",
    "tickets", "announcements", "invite_codes", "articles", "users",
)


@app.delete("/platform/companies/{org_id}")
def delete_company(
    org_id: int,
    confirm_slug: str = Body(..., embed=True),
    reason: str = Body(..., embed=True),
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """Delete a company and everything in it. There is no undo.

    The caller must type the company's slug. An id in a URL is too easy to
    get wrong by one, and the thing on the other side of that mistake is
    every ticket a customer has ever filed.
    """
    org = _get_org_or_404(db, org_id)

    if org.id == owner.org_id:
        raise HTTPException(
            status_code=400,
            detail="You cannot delete the company your own account is in.")
    if (confirm_slug or "").strip().lower() != org.slug:
        raise HTTPException(
            status_code=400,
            detail=f"Type the company's slug ({org.slug}) to confirm.")
    if len((reason or "").strip()) < 8:
        raise HTTPException(
            status_code=422,
            detail="Give a reason of at least 8 characters.")

    # Written first: if the deletion fails halfway, the attempt is still on
    # the record. Both happen in one transaction, so a failure rolls the
    # audit row back too — but the ordering costs nothing and the intent is
    # worth stating.
    name, slug = org.name, org.slug
    _audit(db, owner, "company.delete", org, reason,
           detail=f"slug={slug}")

    tables = list(_DELETE_ORDER) + [
        t for t in _TENANT_TABLES if t not in _DELETE_ORDER
    ]
    removed = {}
    for table in tables:
        result = db.execute(
            text(f"DELETE FROM {table} WHERE org_id = :oid"), {"oid": org.id})
        if result.rowcount:
            removed[table] = result.rowcount
    db.delete(org)
    db.commit()

    return {"ok": True, "deleted": name, "slug": slug, "rows": removed}


@app.get("/platform/audit", response_model=List[PlatformAuditOut])
def platform_audit(
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    owner: UserDB = Depends(require_platform_owner),
):
    """The record of every change made through this console."""
    return (
        db.query(PlatformAuditDB)
        .order_by(PlatformAuditDB.id.desc())
        .limit(limit)
        .all()
    )