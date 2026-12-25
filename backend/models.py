import re
from typing import List, Optional, Dict, Any

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import ForeignKey, Integer, JSON, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from database import Base, TenantMixin

# ══════════════════════ Validation rules ══════════════════════ #

VALID_ROLES = ("Requester", "Technician", "Both")
VALID_STATUSES = ("Open", "In Progress", "Closed")

# Enterprise enquiry form. Closed sets rather than free text so the stored
# values stay comparable — "51-200" and "about 150" are the same answer, and
# only one of them can be counted.
VALID_COMPANY_SIZES = (
    "1-50", "51-200", "201-1000", "1001-5000", "5000+",
)
VALID_TIMELINES = (
    "Immediately", "This quarter", "Next quarter", "6-12 months", "Researching",
)
VALID_TOOLS = (
    "Nothing formal", "Shared inbox", "Spreadsheets", "Jira Service Management",
    "Zendesk", "ServiceNow", "Freshservice", "Other",
)
MIN_PASSWORD_LENGTH = 8
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_password(value: str) -> str:
    if value is None or len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"
        )
    if value.strip() == "":
        raise ValueError("Password cannot be blank")
    return value


def validate_username(value: str) -> str:
    value = (value or "").strip()
    if len(value) < 2:
        raise ValueError("Name must be at least 2 characters long")
    if len(value) > 60:
        raise ValueError("Name must be 60 characters or fewer")
    return value


def validate_email(value: str) -> str:
    value = (value or "").strip().lower()
    if not _EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address")
    return value


# ══════════════════════ ORM models ══════════════════════ #
#
# These use SQLAlchemy 2.0's Mapped[] / mapped_column() style rather than the
# older bare Column() assignments.
#
# WHY: with plain `name = Column(String)`, a type checker sees the attribute as
# `Column[str]` instead of `str`. That made Pylance flag roughly 75 false
# errors — "Column[str] is not assignable to str" on every read, and
# "cannot assign to attribute" on every write — even though the code runs
# perfectly, because SQLAlchemy swaps in the real value at runtime.
#
# Mapped[str] tells the checker what the attribute actually is. The database
# schema produced is identical, so no migration is needed.


class OrganizationDB(Base):
    """A customer company. Everything else in the schema belongs to one.

    `slug` is what people type at sign-in, normalised: lowercase, spaces and
    punctuation collapsed to hyphens. Matching on the slug rather than the
    display name means "Acme Corp", "acme corp" and "ACME-CORP" all reach the
    same company, which is the difference between a login form that works and
    one that technically works.
    """
    __tablename__ = "organizations"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug:       Mapped[str] = mapped_column(String, unique=True, index=True)
    name:       Mapped[str] = mapped_column(String)
    # The subscription belongs to the company, not to a person in it.
    plan:       Mapped[str] = mapped_column(String, default="starter")
    created_at: Mapped[str] = mapped_column(String, default="")

    # ── Suspension ──
    # Set by a platform owner when a company's access is cut off — unpaid
    # invoice, abuse, a customer winding down. A timestamp rather than a
    # boolean for the same reason as every other state in this schema: the
    # column answers "when" as well as "whether", and there is no second
    # column to disagree with it. Empty means active.
    suspended_at:     Mapped[str] = mapped_column(String, default="")
    # Shown to the owner in the console, never to the customer — the people
    # signing in are told their access is suspended, not why, because the
    # reason is a note between the vendor and whoever pays the bill.
    suspended_reason: Mapped[str] = mapped_column(String, default="")

    # ── Approval ──
    # Whether this company may be used yet.
    #
    # The sense is deliberately inverted: pending_since is set when a
    # company is CREATED and cleared when it is approved, so an empty
    # column means approved. Written the other way round — approved_at,
    # set on approval — every company that existed before this feature
    # would have read as pending on the next deploy and every customer
    # would have been locked out at once. Here the default is the safe
    # answer and no backfill is needed.
    pending_since:    Mapped[str] = mapped_column(String, default="")
    rejected_at:      Mapped[str] = mapped_column(String, default="")
    rejected_reason:  Mapped[str] = mapped_column(String, default="")

    @property
    def is_suspended(self) -> bool:
        return bool(str(self.suspended_at or ""))

    @property
    def is_pending(self) -> bool:
        """Waiting on the platform owner, and not yet turned down."""
        return (bool(str(self.pending_since or ""))
                and not str(self.rejected_at or ""))

    @property
    def is_rejected(self) -> bool:
        return bool(str(self.rejected_at or ""))

    @property
    def is_usable(self) -> bool:
        """The one question every sign-in actually asks."""
        return not (self.is_pending or self.is_rejected or self.is_suspended)


class UserDB(TenantMixin, Base):
    __tablename__ = "users"

    id:            Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # NOT unique on its own any more — two companies may both have a
    # "jsmith". Uniqueness is the composite index ix_users_org_name.
    name:          Mapped[str] = mapped_column(String, index=True)
    email:         Mapped[str] = mapped_column(String, default="")
    role:          Mapped[str] = mapped_column(String, default="Requester")
    password_hash: Mapped[str] = mapped_column(String)
    created_at:    Mapped[str] = mapped_column(String, default="")

    # Set when someone signs up asking to be a Technician. Their actual role
    # stays "Requester" until an admin issues a code and they redeem it.
    requested_role: Mapped[str] = mapped_column(String, default="")

    # Brute-force protection
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until:  Mapped[str] = mapped_column(String, default="")

    # ── Email verification ──
    # Timestamp of the last successful verification; empty means never.
    email_verified_at: Mapped[str] = mapped_column(String, default="")
    # SHA-256 of the current 6-digit code, never the code itself.
    verify_code_hash:  Mapped[str] = mapped_column(String, default="")
    verify_expires_at: Mapped[str] = mapped_column(String, default="")
    verify_attempts:   Mapped[int] = mapped_column(Integer, default=0)

    # ── Password reset ──
    # Deliberately NOT reusing the verify_* columns above. They look
    # interchangeable — both hold a hashed six-digit code with an expiry
    # and an attempt count — but the two challenges can be live at the
    # same time: an unverified account asking to reset its password gets
    # a verification code and a reset code within seconds of each other.
    # Sharing the columns means whichever is issued second silently
    # destroys the first, and the person is told their code is wrong when
    # it is simply gone.
    reset_code_hash:   Mapped[str] = mapped_column(String, default="")
    reset_expires_at:  Mapped[str] = mapped_column(String, default="")
    reset_attempts:    Mapped[int] = mapped_column(Integer, default=0)
    # Drives the "hasn't signed in for 30+ days" re-check.
    last_login:        Mapped[str] = mapped_column(String, default="")

    # ── Terms of service ──
    # The TERMS_VERSION this account has accepted. Empty means never, which
    # is also what every pre-existing row migrates to — so bumping the
    # version and adding the column have the same effect: everyone is asked
    # again on their next request.
    terms_version:     Mapped[str] = mapped_column(String, default="")
    terms_accepted_at: Mapped[str] = mapped_column(String, default="")

    # When this account finished (or skipped) the welcome tour. Empty means
    # they haven't seen it. Server-side rather than in the browser so it
    # survives a new device and a cleared cache — the tour reappearing every
    # time someone signs in on their phone would be worse than not having one.
    onboarded_at:      Mapped[str] = mapped_column(String, default="")

    # ── Platform ownership ──
    # Whoever runs Tech Help, as opposed to whoever uses it. Deliberately a
    # separate column rather than a fourth value of `role`: role is compared
    # against "Requester" / "Technician" / "Both" in dozens of places across
    # the backend and the frontend, and a new value would change the meaning
    # of every one of those comparisons at once. This column adds a
    # capability without altering what any existing check means, so an owner
    # is still an ordinary member of their own company for everyday work and
    # only the console asks about this field.
    #
    # Empty means not an owner. Granted by manage.py; never by registration,
    # never by an API call, and never by the demo seed.
    platform_owner_since: Mapped[str] = mapped_column(String, default="")

    @property
    def is_platform_owner(self) -> bool:
        return bool(str(self.platform_owner_since or ""))

    # ── Descriptive only ──
    # Where a technician sits on the team: Level 1-3 or Manager. Nothing in
    # the application reads this to decide what someone may do — permissions
    # come from `role` and only from `role`. Empty for non-technicians.
    tech_level:        Mapped[str] = mapped_column(String, default="")



class TicketDB(TenantMixin, Base):
    __tablename__ = "tickets"

    id:          Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title:       Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(Text, default="")
    status:      Mapped[str] = mapped_column(String, default="Open")
    priority:    Mapped[str] = mapped_column(String, default="Medium")
    created_at:  Mapped[str] = mapped_column(String, default="")
    updated_at:  Mapped[str] = mapped_column(String, default="")
    requester:   Mapped[str] = mapped_column(String, default="")
    technician:  Mapped[str] = mapped_column(String, default="")
    due_date:    Mapped[str] = mapped_column(String, default="")
    category:    Mapped[str] = mapped_column(String, default="")

    # ── Archive / trash ──
    #
    # Human-facing reference, e.g. "TK-AC43". Separate from the primary key
    # because people read these aloud and quote them in email, and a
    # sequential id leaks how many tickets exist.
    ref: Mapped[str] = mapped_column(String, default="", index=True)

    # closed_at is deliberately NOT updated_at: editing a closed ticket moves
    # updated_at, but the archive needs to know when the work was actually
    # finished, because that is what the date filter ranges over.
    # Cleared if a ticket is reopened.
    closed_at: Mapped[str] = mapped_column(String, default="", index=True)

    # Soft delete. Empty string means live — matching the convention used by
    # locked_until and requested_role, which avoids the NULL-comparison
    # differences between SQLite and Postgres.
    #
    # IMPORTANT: every list query must exclude these. Go through _live() in
    # main.py rather than querying TicketDB directly.
    deleted_at: Mapped[str] = mapped_column(String, default="", index=True)
    deleted_by: Mapped[str] = mapped_column(String, default="")

    # JSON columns are Optional because rows created before these existed
    # can hold NULL. Reading code guards with `or []` / `or {}`.
    history: Mapped[Optional[List[str]]]      = mapped_column(JSON, default=list)
    survey:  Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, default=dict)


class CommentDB(TenantMixin, Base):
    __tablename__ = "comments"

    id:          Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_id:   Mapped[int] = mapped_column(Integer, ForeignKey("tickets.id"), index=True)
    author:      Mapped[str] = mapped_column(String)
    author_role: Mapped[str] = mapped_column(String, default="")
    body:        Mapped[str] = mapped_column(Text)
    created_at:  Mapped[str] = mapped_column(String, default="")


class ConversationDB(TenantMixin, Base):
    """A live chat thread between one requester and the helpdesk.

    Conversations start unclaimed and sit in a queue; the first technician to
    answer owns it. The technician column doubles as the claim marker, so
    there is no separate state to keep in sync with it.
    """

    __tablename__ = "conversations"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # "helpdesk" — opened by a requester, unclaimed, any technician may take
    # it. "direct" — between two named people of any role.
    kind:       Mapped[str] = mapped_column(String, default="helpdesk", index=True)

    # These two hold the participants. The names date from when every thread
    # was requester-to-helpdesk; in a direct thread `requester` is whoever
    # opened it and `technician` is the other person, whatever their roles.
    # Code reads them through _participants() rather than by name, so the
    # misnomer stays in one place.
    requester:  Mapped[str] = mapped_column(String, index=True)
    # Empty on a helpdesk thread until a technician picks it up.
    technician: Mapped[str] = mapped_column(String, default="", index=True)
    subject:    Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[str] = mapped_column(String, default="")
    # Bumped on every message, so "most recent activity" sorts without a join.
    updated_at: Mapped[str] = mapped_column(String, default="", index=True)
    closed_at:  Mapped[str] = mapped_column(String, default="", index=True)

    # Read markers, one per *position* rather than per role: two technicians
    # talking are both staff, so keying these off role would give them a
    # single shared marker and break both their unread counts.
    requester_read_at:  Mapped[str] = mapped_column(String, default="")
    technician_read_at: Mapped[str] = mapped_column(String, default="")


class MessageDB(TenantMixin, Base):
    __tablename__ = "messages"

    id:              Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    conversation_id: Mapped[int] = mapped_column(Integer, index=True)
    sender:          Mapped[str] = mapped_column(String)
    body:            Mapped[str] = mapped_column(Text)
    created_at:      Mapped[str] = mapped_column(String, default="", index=True)


class AnnouncementDB(TenantMixin, Base):
    """A notice from the helpdesk to everyone with an account.

    Exactly one announcement is pinned to the dashboard at a time: the most
    recent row whose retired_at is empty. Posting a new one retires the
    previous, so the pinned slot can never hold two. Retired rows stay as
    history rather than being deleted, so "what did they say about the
    migration last month?" is still answerable.
    """

    __tablename__ = "announcements"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title:      Mapped[str] = mapped_column(String, default="")
    body:       Mapped[str] = mapped_column(Text)
    # info | warning | critical — drives the banner's colour, nothing else.
    level:      Mapped[str] = mapped_column(String, default="info")
    author:     Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, default="", index=True)
    updated_at: Mapped[str] = mapped_column(String, default="")
    # Empty means this is the pinned one. Non-empty is history.
    retired_at: Mapped[str] = mapped_column(String, default="", index=True)


class AttachmentDB(TenantMixin, Base):
    __tablename__ = "attachments"

    id:           Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_id:    Mapped[int] = mapped_column(Integer, ForeignKey("tickets.id"), index=True)
    filename:     Mapped[str] = mapped_column(String)
    stored_name:  Mapped[str] = mapped_column(String)
    content_type: Mapped[str] = mapped_column(String, default="")
    size:         Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by:  Mapped[str] = mapped_column(String, default="")
    uploaded_at:  Mapped[str] = mapped_column(String, default="")

    # File bytes, used when STORE_UPLOADS_IN_DB is enabled. Hosts like
    # Render's free tier have no persistent disk, so anything written to
    # backend/uploads/ disappears on the next restart. Keeping the bytes in
    # the database is the simplest way to make uploads survive a deploy
    # without adding an object-storage dependency.
    #
    # When storing on disk (the default), this stays NULL and stored_name
    # points at the file.
    data: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True, default=None)


class InviteCodeDB(TenantMixin, Base):
    """A one-time code that upgrades whoever redeems it to a given role.

    Issued by an admin and delivered out of band (QR code, message, in person).
    The role only takes effect when the recipient redeems it, so possession of
    the code is the proof of authorisation.
    """
    __tablename__ = "invite_codes"

    id:           Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code:         Mapped[str] = mapped_column(String, unique=True, index=True)
    role:         Mapped[str] = mapped_column(String, default="Technician")
    note:         Mapped[str] = mapped_column(String, default="")
    created_by:   Mapped[str] = mapped_column(String, default="")
    created_at:   Mapped[str] = mapped_column(String, default="")
    expires_at:   Mapped[str] = mapped_column(String, default="")
    max_uses:     Mapped[int] = mapped_column(Integer, default=1)
    uses:         Mapped[int] = mapped_column(Integer, default=0)
    revoked:      Mapped[int] = mapped_column(Integer, default=0)  # SQLite has no bool

    # Optional: ties the code to the account that requested the upgrade
    target_user:  Mapped[str] = mapped_column(String, default="")
    last_used_by: Mapped[str] = mapped_column(String, default="")
    last_used_at: Mapped[str] = mapped_column(String, default="")


class ArticleDB(TenantMixin, Base):
    __tablename__ = "articles"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title:      Mapped[str] = mapped_column(String)
    category:   Mapped[str] = mapped_column(String, default="")
    summary:    Mapped[str] = mapped_column(Text, default="")
    body:       Mapped[str] = mapped_column(Text, default="")
    keywords:   Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[str] = mapped_column(String, default="")
    updated_at: Mapped[str] = mapped_column(String, default="")


class SalesEnquiryDB(Base):
    """An Enterprise enquiry from the public pricing page.

    THE ONE TABLE THAT IS NOT TENANT SCOPED — organizations is the other,
    and for the same underlying reason.

    Every other table here inherits TenantMixin and is filtered to one
    company by the session listener in database.py, which fails closed. This
    one deliberately does not, and it is worth being explicit about why: the
    person filling in this form does not have a company in the system yet.
    That is the entire point of the enquiry. There is no org_id to scope it
    to, and inventing one — pinning every row to org 1 so the shape matches
    — would be a lie that the next person to read this schema would have to
    reverse-engineer.

    So it sits outside the tenancy system, and because it does, every query
    against it MUST do its own access control. Nothing in the session
    listener will catch a mistake here the way it would anywhere else. The
    read endpoint checks for an admin of the founding organisation; see
    main.py.

    No IP address is stored. Rate limiting needs one for a few minutes, so
    it is held in memory and never written down — a demo asking strangers
    for their name and employer should not also keep a log of where they
    were sitting.
    """
    __tablename__ = "sales_enquiries"

    id:            Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    full_name:     Mapped[str] = mapped_column(String)
    work_email:    Mapped[str] = mapped_column(String, index=True)
    job_title:     Mapped[str] = mapped_column(String, default="")
    company:       Mapped[str] = mapped_column(String, index=True)
    company_size:  Mapped[str] = mapped_column(String, default="")
    seats:         Mapped[int] = mapped_column(Integer, default=0)
    current_tool:  Mapped[str] = mapped_column(String, default="")
    timeline:      Mapped[str] = mapped_column(String, default="")
    country:       Mapped[str] = mapped_column(String, default="")
    message:       Mapped[str] = mapped_column(Text, default="")

    created_at:    Mapped[str] = mapped_column(String, default="", index=True)

    # Derived state rather than a boolean, consistent with the rest of the
    # schema: empty means outstanding, a timestamp means dealt with, and the
    # row carries when and by whom without a second audit table.
    handled_at:    Mapped[str] = mapped_column(String, default="")
    handled_by:    Mapped[str] = mapped_column(String, default="")


class RateLimitDB(Base):
    """Counters for the per-client throttles.

    In a table rather than a dict because a dict lives in one Python
    process. The moment the application runs with two uvicorn workers,
    or two instances behind a load balancer, each process keeps its own
    counters and the effective limit is multiplied by the number of
    processes — silently, and in the direction that favours whoever is
    abusing the endpoint.

    Not tenant scoped: a throttle is keyed on a client, usually before
    anyone has signed in, so there is no company to scope it to.

    The cost is one upsert per throttled request. That is only
    acceptable because the throttled endpoints are the rare ones —
    sign-up, password reset, redeeming a code, submitting an enquiry —
    and never the hot paths. Putting this in front of /tickets would be
    a different and much worse trade.
    """
    __tablename__ = "rate_limits"

    # "<bucket>:<client>", e.g. "recovery:203.0.113.9".
    bucket_key:   Mapped[str] = mapped_column(String, primary_key=True)
    # Start of the window this count belongs to. A window that has
    # expired is not deleted; the next request through resets it in
    # place, which keeps the whole operation a single statement.
    window_start: Mapped[str] = mapped_column(String, default="", index=True)
    hits:         Mapped[int] = mapped_column(Integer, default=0)


class PlatformAuditDB(Base):
    """Every change a platform owner makes to a customer company.

    THE THIRD TABLE THAT IS NOT TENANT SCOPED, and the only one whose whole
    purpose is to record actions that crossed between companies. Scoping it
    to a tenant would be self-defeating: the row exists precisely because
    someone reached outside their own company, and the customer whose
    company was acted upon is not the party the record is kept for.

    Written on every write the console performs. Reads are not logged,
    because the console cannot read anything private — it is restricted to
    counts and company metadata, and a log of "the owner looked at a number
    of tickets" would be noise that makes the real entries harder to find.
    If the console is ever extended to open a customer's content, that
    decision and a read-logging rule belong in the same commit.

    Nothing deletes from this table. The console offers no way to, and that
    is deliberate — a tamper-proof-ish record is worth more than a tidy one.
    """
    __tablename__ = "platform_audit"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    at:         Mapped[str] = mapped_column(String, default="", index=True)
    # Stored as text, not a foreign key to users.id. The record has to
    # outlive the account: if the owner's row is ever removed, "who did
    # this" must not become NULL.
    actor:      Mapped[str] = mapped_column(String, default="", index=True)

    action:     Mapped[str] = mapped_column(String, default="")
    # Which company was acted upon. Same reasoning — id for correlation,
    # name captured at the time so the entry still reads correctly after a
    # rename or a deletion.
    org_id:     Mapped[int] = mapped_column(Integer, default=0, index=True)
    org_name:   Mapped[str] = mapped_column(String, default="")

    # Free text from the owner. Required by the endpoints: an unexplained
    # suspension is the thing this table exists to prevent.
    reason:     Mapped[str] = mapped_column(Text, default="")
    # Before/after for the field that changed, as plain text.
    detail:     Mapped[str] = mapped_column(Text, default="")


# ══════════════════════ Pydantic schemas ══════════════════════ #

# ── Users ── #

class UserCreate(BaseModel):
    """Self-service signup.

    Note there is deliberately NO role field. Roles are assigned by an admin
    after the fact — otherwise anyone could sign themselves up as "Both" and
    gain admin powers. The only exception is the very first account created
    on a fresh install, which the server promotes to admin so the system is
    usable at all.
    """
    name: str
    email: str
    password: str
    # The company this account belongs to. If no company with this name
    # exists yet, one is created and this account becomes its administrator
    # — that is how a new customer onboards. If it does exist, the account
    # joins it as a User and an admin there can promote them.
    company: str = ""
    # The plan to put the company on. Applied ONLY when this registration
    # founds a new company; ignored entirely when joining an existing one,
    # because the subscription belongs to the company and a new joiner must
    # not be able to change their employer's tier by signing up. The server
    # decides which case this is, not the form.
    company_plan: str = "starter"
    # A request, not a grant. The server always creates the account as a
    # Requester; this only records what they asked for so an admin can see it.
    requested_role: str = ""

    @field_validator("requested_role")
    @classmethod
    def _check_requested(cls, v: str) -> str:
        return v if v == "Technician" else ""

    _v_name  = field_validator("name")(validate_username)
    _v_email = field_validator("email")(validate_email)
    _v_pass  = field_validator("password")(validate_password)

    @field_validator("company_plan")
    @classmethod
    def _plan_known(cls, v: str) -> str:
        return _validate_plan(v)


class InviteCreate(BaseModel):
    role: str = "Technician"
    note: str = ""
    expires_days: int = 14
    max_uses: int = 1
    target_user: str = ""

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        # Requester is the default for everyone, so a code for it is pointless
        if v not in ("Technician", "Both"):
            raise ValueError("Invite role must be Technician or Both")
        return v

    @field_validator("expires_days")
    @classmethod
    def _check_expiry(cls, v: int) -> int:
        if not 1 <= v <= 365:
            raise ValueError("Expiry must be between 1 and 365 days")
        return v

    @field_validator("max_uses")
    @classmethod
    def _check_uses(cls, v: int) -> int:
        if not 1 <= v <= 50:
            raise ValueError("Max uses must be between 1 and 50")
        return v


class InviteRedeem(BaseModel):
    code: str


class InviteOut(BaseModel):
    id: int
    code: str
    role: str
    note: str
    created_by: str
    created_at: str
    expires_at: str
    max_uses: int
    uses: int
    revoked: int
    target_user: str
    last_used_by: str
    last_used_at: str

    model_config = ConfigDict(from_attributes=True)


class UserPasswordReset(BaseModel):
    password: str

    _v_pass = field_validator("password")(validate_password)


class UserEmailUpdate(BaseModel):
    email: str

    _v_email = field_validator("email")(validate_email)


MAX_MESSAGE_LENGTH = 2000


class MessageIn(BaseModel):
    body: str

    @field_validator("body")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Type a message first")
        if len(v) > MAX_MESSAGE_LENGTH:
            raise ValueError(f"Messages are limited to {MAX_MESSAGE_LENGTH} characters")
        return v


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    sender: str
    body: str
    created_at: str = ""

    model_config = {"from_attributes": True}


class ConversationStart(BaseModel):
    """Opening a thread.

    `to` empty means the shared helpdesk queue, which only a requester can
    post to. Anyone can name a person instead.
    """
    body: str
    subject: str = ""
    to: str = ""

    @field_validator("body")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Type a message first")
        if len(v) > MAX_MESSAGE_LENGTH:
            raise ValueError(f"Messages are limited to {MAX_MESSAGE_LENGTH} characters")
        return v


class ConversationOut(BaseModel):
    id: int
    kind: str = "helpdesk"
    requester: str
    technician: str = ""
    subject: str = ""
    # Who the viewer is talking to, worked out per request — "Helpdesk" when
    # a queue thread hasn't been picked up yet.
    other: str = ""
    other_role: str = ""
    created_at: str = ""
    updated_at: str = ""
    closed_at: str = ""
    # Filled in by the endpoint, not stored.
    unread: int = 0
    last_message: str = ""
    last_sender: str = ""

    model_config = {"from_attributes": True}

    @field_validator("kind", "technician", "subject", "created_at",
                     "updated_at", "closed_at", mode="before")
    @classmethod
    def _no_nulls(cls, v):
        return "" if v is None else v


class VerifyRequest(BaseModel):
    # Usernames are unique per company, not globally, so a code cannot be
    # redeemed without saying which company it belongs to. Without this
    # the lookup matched whichever row came first — and, because the
    # session had no company bound, raised TenancyError before it even
    # got that far.
    company: str
    username: str
    code: str

    @field_validator("code")
    @classmethod
    def _six_digits(cls, v: str) -> str:
        v = (v or "").strip().replace(" ", "")
        if not (len(v) == 6 and v.isdigit()):
            raise ValueError("Enter the 6-digit code from your email")
        return v


class ResendCodeRequest(BaseModel):
    company: str
    username: str


class ForgotPasswordRequest(BaseModel):
    """Ask for a reset code."""
    company: str
    username: str


class ResetPasswordRequest(BaseModel):
    company: str
    username: str
    code: str
    new_password: str

    @field_validator("code")
    @classmethod
    def _six_digits(cls, v: str) -> str:
        v = (v or "").strip().replace(" ", "")
        if not (len(v) == 6 and v.isdigit()):
            raise ValueError("The code is six digits.")
        return v

    @field_validator("new_password")
    @classmethod
    def _long_enough(cls, v: str) -> str:
        if len(v or "") < MIN_PASSWORD_LENGTH:
            raise ValueError(
                f"Use at least {MIN_PASSWORD_LENGTH} characters.")
        return v


class ForgotUsernameRequest(BaseModel):
    """The only thing the person still has is an email address."""
    email: str


VALID_ANNOUNCEMENT_LEVELS = ("info", "warning", "critical")


class AnnouncementIn(BaseModel):
    """What a technician or admin submits."""
    title: str = ""
    body: str
    level: str = "info"

    @field_validator("body")
    @classmethod
    def _body_not_empty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("An announcement needs a message")
        if len(v) > 4000:
            raise ValueError("Announcements are limited to 4000 characters")
        return v

    @field_validator("title")
    @classmethod
    def _title_length(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) > 120:
            raise ValueError("Title is limited to 120 characters")
        return v

    @field_validator("level")
    @classmethod
    def _check_level(cls, v: str) -> str:
        if v not in VALID_ANNOUNCEMENT_LEVELS:
            raise ValueError(
                f"Level must be one of: {', '.join(VALID_ANNOUNCEMENT_LEVELS)}"
            )
        return v


class AnnouncementOut(BaseModel):
    id: int
    title: str = ""
    body: str
    level: str = "info"
    author: str
    created_at: str = ""
    updated_at: str = ""
    retired_at: str = ""

    model_config = {"from_attributes": True}

    @field_validator("title", "level", "created_at", "updated_at", "retired_at",
                     mode="before")
    @classmethod
    def _no_nulls(cls, v):
        return "" if v is None else v


class AdminUserCreate(BaseModel):
    """An account created by an admin on someone else's behalf.

    Unlike UserCreate this one *does* carry a role. Self-signup must never
    take a role from the client, but this path is reached only through a
    dependency that has already established the caller is an admin, so
    granting one here is the deliberate act the signup lockdown pushes
    people towards.
    """
    name: str
    email: str
    password: str
    role: str = "Requester"

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in VALID_ROLES:
            raise ValueError(f"Role must be one of: {', '.join(VALID_ROLES)}")
        return v

    _v_name  = field_validator("name")(validate_username)
    _v_email = field_validator("email")(validate_email)
    _v_pass  = field_validator("password")(validate_password)


class UserRoleUpdate(BaseModel):
    role: str

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in VALID_ROLES:
            raise ValueError(f"Role must be one of: {', '.join(VALID_ROLES)}")
        return v


VALID_TECH_LEVELS = ("", "Level 1", "Level 2", "Level 3", "Manager")

VALID_PLANS = ("starter", "professional", "enterprise")


def _validate_plan(v: str) -> str:
    if v not in VALID_PLANS:
        raise ValueError(f"Plan must be one of: {', '.join(VALID_PLANS)}")
    return v


class UserLevelUpdate(BaseModel):
    """Admin setting a technician's level. Display only."""
    tech_level: str

    @field_validator("tech_level")
    @classmethod
    def _check_level(cls, v: str) -> str:
        if v not in VALID_TECH_LEVELS:
            raise ValueError(
                "Level must be one of: " + ", ".join(x for x in VALID_TECH_LEVELS if x))
        return v


class UserPlanUpdate(BaseModel):
    plan: str

    @field_validator("plan")
    @classmethod
    def _check_plan(cls, v: str) -> str:
        if v not in VALID_PLANS:
            raise ValueError(f"Plan must be one of: {', '.join(VALID_PLANS)}")
        return v


class PlanFeature(BaseModel):
    text: str
    included: bool = True


class PlanOut(BaseModel):
    id: str
    name: str
    tagline: str
    price: str
    price_note: str
    highlight: bool = False
    cta: str
    features: List[PlanFeature]


class UserOut(BaseModel):
    id: int
    name: str
    role: str
    email: Optional[str] = ""
    requested_role: Optional[str] = ""
    tech_level: Optional[str] = ""
    onboarded_at: Optional[str] = ""

    model_config = ConfigDict(from_attributes=True)


# ── Tickets ── #

class TicketCreate(BaseModel):
    title: str
    description: str = ""
    requester: str
    technician: str = ""
    priority: str = "Medium"
    status: str = "Open"
    due_date: str = ""
    category: str = ""
    survey: Dict[str, Any] = {}


class TicketUpdate(BaseModel):
    title: str
    description: str = ""
    requester: str
    technician: str = ""
    priority: str = "Medium"
    status: str = "Open"
    due_date: str = ""
    category: str = ""
    survey: Dict[str, Any] = {}


class TicketStatusUpdate(BaseModel):
    status: str



class TicketOut(BaseModel):
    id: int
    title: str
    description: str
    status: str
    priority: str
    created_at: str
    updated_at: str
    requester: str
    technician: str
    due_date: str
    history: List[str] = []
    category: Optional[str] = ""
    survey: Dict[str, Any] = {}

    # Archive and trash bookkeeping. Empty string means "not closed" and
    # "not deleted" respectively, which keeps every filter a plain string
    # comparison instead of a NULL check.
    ref: str = ""
    closed_at: str = ""
    deleted_at: str = ""
    deleted_by: str = ""

    # Rows written before these columns existed can hold NULL; coerce so the
    # response schema stays a predictable shape for the frontend.
    @field_validator("history", "survey", mode="before")
    @classmethod
    def _no_nulls(cls, v, info):
        if v is None:
            return [] if info.field_name == "history" else {}
        return v

    @field_validator("category", "ref", "closed_at", "deleted_at", "deleted_by",
                     mode="before")
    @classmethod
    def _no_null_strings(cls, v):
        return "" if v is None else v

    model_config = ConfigDict(from_attributes=True)


# ── Comments ── #

class CommentCreate(BaseModel):
    body: str


class CommentOut(BaseModel):
    id: int
    ticket_id: int
    author: str
    author_role: str
    body: str
    created_at: str

    model_config = ConfigDict(from_attributes=True)


# ── Attachments ── #

class AttachmentOut(BaseModel):
    id: int
    ticket_id: int
    filename: str
    content_type: str
    size: int
    uploaded_by: str
    uploaded_at: str

    model_config = ConfigDict(from_attributes=True)


# ── Knowledge base ── #

class ArticleCreate(BaseModel):
    title: str
    category: str = ""
    summary: str = ""
    body: str = ""
    keywords: str = ""


class ArticleOut(BaseModel):
    id: int
    title: str
    category: str
    summary: str
    body: str
    keywords: str
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)


# ── Sales enquiries ── #

class SalesEnquiryCreate(BaseModel):
    """The Enterprise contact form.

    Every field is required, which is a deliberate choice about what this
    form is for rather than an oversight: an enterprise enquiry that does
    not say how many seats or when is not a qualified lead, and the person
    answering it would only have to write back and ask.

    `website` is a honeypot. It is rendered off-screen and hidden from
    assistive technology, so a person never sees it and never fills it in.
    Anything that does fill it in is a bot filling in every field it finds,
    and the endpoint drops the submission. It costs one string and catches
    the overwhelming majority of unsophisticated form spam without putting
    a CAPTCHA in front of a real customer.
    """
    full_name: str
    work_email: str
    job_title: str
    company: str
    company_size: str
    seats: int
    current_tool: str
    timeline: str
    country: str
    message: str
    website: str = ""          # honeypot; must stay empty

    @field_validator("full_name", "job_title", "company", "country")
    @classmethod
    def _required_text(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if len(cleaned) < 2:
            raise ValueError("This field is required.")
        if len(cleaned) > 120:
            raise ValueError("That is longer than 120 characters.")
        return cleaned

    @field_validator("work_email")
    @classmethod
    def _email(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        # Not a full RFC check — those reject valid addresses and accept
        # nonsense. This catches typing a name into the email box.
        if "@" not in cleaned or "." not in cleaned.split("@")[-1] or len(cleaned) < 6:
            raise ValueError("That does not look like an email address.")
        if len(cleaned) > 254:
            raise ValueError("That email address is too long.")
        return cleaned

    @field_validator("message")
    @classmethod
    def _message(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if len(cleaned) < 10:
            raise ValueError("Please say a little about what you need.")
        if len(cleaned) > 4000:
            raise ValueError("Please keep this under 4000 characters.")
        return cleaned

    @field_validator("company_size")
    @classmethod
    def _size(cls, v: str) -> str:
        if v not in VALID_COMPANY_SIZES:
            raise ValueError("Choose a company size.")
        return v

    @field_validator("timeline")
    @classmethod
    def _timeline(cls, v: str) -> str:
        if v not in VALID_TIMELINES:
            raise ValueError("Choose a timeline.")
        return v

    @field_validator("current_tool")
    @classmethod
    def _tool(cls, v: str) -> str:
        if v not in VALID_TOOLS:
            raise ValueError("Choose what you use today.")
        return v

    @field_validator("seats")
    @classmethod
    def _seats(cls, v: int) -> int:
        if not isinstance(v, int) or v < 1:
            raise ValueError("Enter how many technicians need an account.")
        if v > 100000:
            raise ValueError("Please contact us directly for that many seats.")
        return v


class SalesEnquiryOut(BaseModel):
    id: int
    full_name: str
    work_email: str
    job_title: str
    company: str
    company_size: str
    seats: int
    current_tool: str
    timeline: str
    country: str
    message: str
    created_at: str
    handled_at: str
    handled_by: str


# ── Platform console ── #
#
# Note what these do NOT carry: no ticket titles, no descriptions, no
# comments, no messages, no email addresses of a customer's staff. The
# console answers "how is this company doing" with counts and dates, and
# cannot answer "what is in their tickets" at all — not because the UI
# omits it, but because the serialiser has nowhere to put it. That is the
# difference between a policy and a guarantee.

class PlatformCompanyOut(BaseModel):
    """One customer company, as the owner's console sees it."""
    id: int
    name: str
    slug: str
    plan: str
    created_at: str

    suspended_at: str
    suspended_reason: str

    pending_since: str
    rejected_at: str
    rejected_reason: str

    # Headcount by role.
    users_total: int
    admins: int
    technicians: int
    requesters: int

    # Workload by status. Counts only.
    tickets_total: int
    tickets_open: int
    tickets_in_progress: int
    tickets_closed: int

    # The most recent ticket activity in the company, as a timestamp. Lets
    # the console show "quiet for three months" without reading anything.
    last_activity: str


class TicketPage(BaseModel):
    """One page of the queue.

    `total` counts everything matching the filters, not the page, so a
    client can draw "showing 1-50 of 4,812" and know whether there is a
    next page without asking for one.
    """
    items: List[TicketOut]
    total: int
    limit: int
    offset: int


class PendingCompanyOut(BaseModel):
    """A company waiting to be let in.

    Carries the registration details and nothing else, because that is
    all an approval decision needs: who applied, how to reach them, what
    they called the company and which plan they picked. There is no
    field here for anything a company's own people would consider
    private, and there is nothing to read yet anyway — a pending company
    cannot be signed in to, so it has no tickets.
    """
    id: int
    name: str
    slug: str
    plan: str
    created_at: str
    pending_since: str

    # The founder: whoever registered it, and therefore its first admin.
    founder: str
    founder_email: str


class PlatformOverviewOut(BaseModel):
    """Totals across every company."""
    companies: int
    companies_suspended: int
    users: int
    tickets: int
    tickets_open: int
    by_plan: Dict[str, int]


class PlatformAuditOut(BaseModel):
    id: int
    at: str
    actor: str
    action: str
    org_id: int
    org_name: str
    reason: str
    detail: str


class CompanySuspend(BaseModel):
    """Suspending or reactivating a company. The reason is not optional."""
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) < 8:
            raise ValueError(
                "Give a reason of at least 8 characters — it goes in the "
                "audit record and is the only account of why this happened.")
        if len(v) > 500:
            raise ValueError("Keep the reason under 500 characters.")
        return v


class CompanyPlanChange(BaseModel):
    plan: str
    reason: str

    @field_validator("plan")
    @classmethod
    def _plan(cls, v: str) -> str:
        return _validate_plan(v)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) < 8:
            raise ValueError("Give a reason of at least 8 characters.")
        return v[:500]


class CompanyRejection(BaseModel):
    """Turning a registration down. The reason is shown to nobody but
    the owner and the audit record, so it can be blunt."""
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) < 8:
            raise ValueError("Give a reason of at least 8 characters.")
        return v[:500]


class CompanyApproval(BaseModel):
    """Approving needs no justification, so the note is optional."""
    note: str = "" 