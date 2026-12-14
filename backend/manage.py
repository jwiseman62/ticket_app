#!/usr/bin/env python3
"""Command-line admin tool.

For when you're locked out, forgot which username you used, or need to
promote someone to admin without going through the web UI.

Run from the backend/ folder with your virtualenv active:

    python manage.py list
    python manage.py whoami
    python manage.py reset <username>
    python manage.py promote <username>
    python manage.py unlock <username>
    python manage.py create-admin <username> <email>

Passwords are hashed with PBKDF2 and cannot be read back — "reset" sets a
new one rather than revealing the old one.
"""

import getpass
import sys
from contextlib import contextmanager

from auth import MAX_FAILED_LOGINS, hash_password, is_locked_out, utc_now_iso
from database import Base, SessionLocal, cross_org, engine, migrate
from models import (
    MIN_PASSWORD_LENGTH, VALID_ROLES, InviteCodeDB, OrganizationDB,
    TicketDB, UserDB,
)

Base.metadata.create_all(bind=engine)
migrate()


# ── Database session ────────────────────────────────────────────── #

@contextmanager
def cli_session():
    """A session that can see every company.

    Every table but `organizations` is scoped to one company by the
    listener in database.py, which fails closed: a query with no company
    bound raises rather than returning everyone's rows. That is right for
    the API, where the company comes from the caller's token.

    This tool has no caller and no token. It is run from a shell by
    whoever owns the database, usually because the web app is not usable
    — locked out, forgotten username, no admin left. Scoping it to a
    company would mean knowing which company before you can ask which
    companies exist.

    So the hatch is opened explicitly, with a reason, exactly as
    cross_org requires. It stays open only for the one command being run.
    """
    db = SessionLocal()
    try:
        with cross_org(db, "the admin CLI is run by the database owner and "
                           "has no company in context"):
            yield db
    finally:
        db.close()


# ── Output helpers ──────────────────────────────────────────────── #

def ok(msg):    print(f"  \033[32m✓\033[0m {msg}")
def warn(msg):  print(f"  \033[33m!\033[0m {msg}")
def fail(msg):  print(f"  \033[31m✗\033[0m {msg}")


def find_user(db, name, company=""):
    """Case-insensitive lookup so 'Jeff' finds 'jeff'.

    Usernames are unique per company, not globally — two companies may
    both have a 'jsmith', and the demo seed alone creates two accounts
    called 'demo.admin'. A lookup by name alone is therefore ambiguous,
    and quietly returning the first match is how the wrong account gets
    its password reset or its role changed.

    So an ambiguous name is refused and the candidates are printed.
    Narrow it with a company, or with the numeric id from `list`:

        python manage.py promote demo.admin --company "Globex"
        python manage.py promote 10
    """
    name = (name or "").strip()

    # A bare number is an id from `list`, which is never ambiguous.
    if name.isdigit():
        return db.query(UserDB).filter(UserDB.id == int(name)).first()

    matches = [u for u in db.query(UserDB).order_by(UserDB.id).all()
               if u.name.lower() == name.lower()]

    if company:
        wanted = _slug(company)
        orgs = {o.id: o for o in db.query(OrganizationDB).all()}
        matches = [u for u in matches
                   if u.org_id in orgs
                   and (orgs[u.org_id].slug == wanted
                        or orgs[u.org_id].name.lower() == company.strip().lower())]

    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]

    orgs = {o.id: o for o in db.query(OrganizationDB).all()}
    fail(f"'{name}' exists in {len(matches)} companies. Say which one:")
    for u in matches:
        org = orgs.get(u.org_id)
        print(f"      id {u.id:<4} {u.name:<20} {org.name if org else '?'}")
    print(f'\n    python manage.py <command> {name} --company "<company name>"')
    print(f"    python manage.py <command> <id>")
    return None


def _slug(text_value: str) -> str:
    """Normalise a typed company name, the same way main.org_slug does.

    Duplicated rather than imported: importing main here would boot the
    whole FastAPI application — routes, CORS, the startup backfill and its
    console banner — to borrow nine lines. The two must agree, and the
    test suite asserts that they do.
    """
    out = "".join(c.lower() if c.isalnum() else "-" for c in (text_value or ""))
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[:60]


def prompt_new_password() -> str:
    while True:
        pw = getpass.getpass("  New password: ")
        if len(pw) < MIN_PASSWORD_LENGTH:
            fail(f"Must be at least {MIN_PASSWORD_LENGTH} characters.")
            continue
        if pw != getpass.getpass("  Confirm password: "):
            fail("Passwords don't match.")
            continue
        return pw


# ── Commands ────────────────────────────────────────────────────── #

def cmd_list():
    """Show every account, its role, email, and lock status."""
    with cli_session() as db:
        users = db.query(UserDB).order_by(UserDB.id).all()
        if not users:
            warn("No accounts exist yet.")
            print("\n  The database is empty, so the NEXT account registered")
            print("  through the web app automatically becomes the admin.")
            return

        orgs = {o.id: o.name for o in db.query(OrganizationDB).all()}

        print(f"\n  {len(users)} account(s):\n")
        print(f"  {'ID':<4} {'USERNAME':<18} {'COMPANY':<22} {'ROLE':<12} "
              f"{'EMAIL':<26} STATUS")
        print(f"  {'-'*4} {'-'*18} {'-'*22} {'-'*12} {'-'*26} {'-'*16}")

        for u in users:
            locked = is_locked_out(u)
            if locked:
                statuses = [f"LOCKED {max(1, locked//60)}m"]
            else:
                statuses = []
                if (u.failed_logins or 0) > 0:
                    statuses.append(f"{u.failed_logins}/{MAX_FAILED_LOGINS} failed")
            if not u.email:
                statuses.append("no email")
            status = ", ".join(statuses) or "ok"

            marker = " *" if u.role == "Both" else "  "
            if u.is_platform_owner:
                marker = " ◆"
            company = orgs.get(u.org_id, "—")
            print(f"  {u.id:<4} {u.name:<18} {company[:22]:<22} {u.role:<12} "
                  f"{(u.email or '—'):<26} {status}{marker}")

        admins = [f"{u.name} ({orgs.get(u.org_id, '?')})"
                  for u in users if u.role == "Both"]
        owners = [u.name for u in users if u.is_platform_owner]
        print(f"\n  * = company admin. Admins: "
              f"{', '.join(admins) if admins else 'NONE'}")
        if owners:
            print(f"  ◆ = platform owner. Owners: {', '.join(owners)}")

        if not admins:
            warn("No admin account exists.")
            print("    Fix with:  python manage.py promote <username>")


def cmd_whoami():
    """Best-effort guess at which account is yours, based on ticket activity."""
    with cli_session() as db:
        users = db.query(UserDB).order_by(UserDB.id).all()
        if not users:
            warn("No accounts exist yet.")
            return

        print("\n  Accounts, most-likely-yours first:\n")
        scored = []
        for u in users:
            filed = db.query(TicketDB).filter(TicketDB.requester == u.name).count()
            assigned = db.query(TicketDB).filter(TicketDB.technician == u.name).count()
            score = (u.role == "Both") * 100 + filed + assigned - u.id
            scored.append((score, u, filed, assigned))

        for _s, u, filed, assigned in sorted(scored, key=lambda x: -x[0]):
            bits = []
            if u.role == "Both":
                bits.append("ADMIN")
            if filed:
                bits.append(f"filed {filed}")
            if assigned:
                bits.append(f"assigned {assigned}")
            print(f"  {u.name:<20} {u.role:<12} {', '.join(bits) or 'no activity'}")

        print("\n  Passwords can't be recovered — they're hashed one-way.")
        print("  Set a new one with:  python manage.py reset <username>")


def cmd_reset(name, company=""):
    """Set a new password and clear any lockout."""
    with cli_session() as db:
        user = find_user(db, name, company)
        if not user:
            fail(f"No account named '{name}'.")
            print("     Run 'python manage.py list' to see valid usernames.")
            return 1

        print(f"\n  Resetting password for '{user.name}' (role: {user.role})")
        pw = prompt_new_password()

        user.password_hash = hash_password(pw)
        user.failed_logins = 0
        user.locked_until = ""
        db.commit()

        ok(f"Password updated for '{user.name}'. Any lockout was cleared.")
        if user.role != "Both":
            warn(f"Note: '{user.name}' is a {user.role}, not an admin.")
            print(f"     To make them admin:  python manage.py promote {user.name}")
    return 0


def cmd_promote(name, role="Both", company=""):
    """Change a user's role. Defaults to admin."""
    if role not in VALID_ROLES:
        fail(f"Role must be one of: {', '.join(VALID_ROLES)}")
        return 1

    with cli_session() as db:
        user = find_user(db, name, company)
        if not user:
            fail(f"No account named '{name}'.")
            return 1
        old = user.role
        user.role = role
        db.commit()
        ok(f"'{user.name}': {old} → {role}")
    return 0


def cmd_unlock(name, company=""):
    """Clear a lockout caused by too many failed logins."""
    with cli_session() as db:
        user = find_user(db, name, company)
        if not user:
            fail(f"No account named '{name}'.")
            return 1
        user.failed_logins = 0
        user.locked_until = ""
        db.commit()
        ok(f"'{user.name}' unlocked. You can sign in again immediately.")
    return 0


def cmd_invite(role="Technician", target=""):
    """Mint an access code from the terminal."""
    import secrets as _secrets
    from datetime import timedelta
    from auth import utc_now

    if role not in ("Technician", "Both"):
        fail("Role must be Technician or Both")
        return 1

    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    with cli_session() as db:
        if target:
            if not find_user(db, target):
                fail(f"No account named '{target}'.")
                return 1
        for _ in range(5):
            body = "".join(_secrets.choice(alphabet) for _ in range(8))
            code = f"TECH-{body[:4]}-{body[4:]}"
            if not db.query(InviteCodeDB).filter(InviteCodeDB.code == code).first():
                break
        expires = (utc_now() + timedelta(days=14)).isoformat(timespec="seconds")
        db.add(InviteCodeDB(
            code=code, role=role, note="issued via manage.py",
            created_by="cli", created_at=utc_now_iso(), expires_at=expires,
            max_uses=1, uses=0, revoked=0, target_user=target,
        ))
        db.commit()
        ok(f"Code created: {code}")
        print(f"     grants : {role}")
        print(f"     for    : {target or 'anyone'}")
        print(f"     expires: {expires[:10]}")
        print(f"\n     They redeem it at /redeem after signing in.")
    return 0


def cmd_pending():
    """Show accounts waiting for technician approval."""
    with cli_session() as db:
        rows = (db.query(UserDB)
                  .filter(UserDB.requested_role != "", UserDB.role == "Requester")
                  .all())
        if not rows:
            ok("Nobody is waiting for approval.")
            return 0
        print(f"\n  {len(rows)} pending request(s):\n")
        for u in rows:
            print(f"  {u.name:<20} wants {u.requested_role:<12} {u.email or '(no email)'}")
        print(f"\n  Approve with:  python manage.py invite Technician <username>")
    return 0


def cmd_create_admin(name, email):
    """Create a brand-new admin account."""
    with cli_session() as db:
        if find_user(db, name):
            fail(f"'{name}' already exists. Use 'promote' or 'reset' instead.")
            return 1

        print(f"\n  Creating admin account '{name}' <{email}>")
        pw = prompt_new_password()

        db.add(UserDB(
            name=name, email=email.strip().lower(), role="Both",
            password_hash=hash_password(pw), created_at=utc_now_iso(),
        ))
        db.commit()
        ok(f"Admin account '{name}' created. You can sign in now.")
    return 0


# ── Entry point ─────────────────────────────────────────────────── #

def cmd_owner(action="list", name="", company=""):
    """Grant, revoke or list platform ownership.

    A platform owner can see every company's metadata in the console at
    /platform. This is the only way to become one: there is no API
    endpoint, no registration path, and nothing in the demo seed. Running
    this command requires access to the database, which is the point.
    """
    if action not in ("list", "grant", "revoke"):
        fail("Usage: python manage.py owner [list|grant|revoke] <username>")
        return 1

    with cli_session() as db:
        orgs = {o.id: o.name for o in db.query(OrganizationDB).all()}

        if action == "list":
            owners = [u for u in db.query(UserDB).order_by(UserDB.id).all()
                      if u.is_platform_owner]
            if not owners:
                warn("No platform owners. The console is unreachable.")
                print("\n  Grant one with:  python manage.py owner grant <username>")
                return 0
            print(f"\n  {len(owners)} platform owner(s):\n")
            for u in owners:
                print(f"    {u.name:<20} {orgs.get(u.org_id, '?'):<24} "
                      f"since {u.platform_owner_since}")
            print()
            return 0

        if not name:
            fail(f"Which account? python manage.py owner {action} <username>")
            return 1

        user = find_user(db, name, company)
        if not user:
            # find_user has already explained an ambiguous name.
            if not any(u.name.lower() == name.strip().lower()
                       for u in db.query(UserDB).all()):
                fail(f"No account named '{name}'.")
            return 1

        where = orgs.get(user.org_id, "?")

        if action == "grant":
            if user.is_platform_owner:
                warn(f"'{user.name}' ({where}) is already a platform owner "
                     f"- since {user.platform_owner_since}.")
                return 0
            user.platform_owner_since = utc_now_iso()
            db.commit()
            ok(f"'{user.name}' ({where}) is now a platform owner.")
            print("\n    They can reach the console at /platform after signing")
            print("    in again - the flag is read when the token is issued.")
            return 0

        if not user.is_platform_owner:
            warn(f"'{user.name}' ({where}) is not a platform owner.")
            return 0

        remaining = [u for u in db.query(UserDB).all()
                     if u.is_platform_owner and u.id != user.id]
        user.platform_owner_since = ""
        db.commit()
        ok(f"'{user.name}' ({where}) is no longer a platform owner.")
        if not remaining:
            warn("That was the last owner. The console is now unreachable "
                 "until you grant another.")
        return 0


def cmd_prune(confirm=""):
    """List tables the application no longer defines, and offer to drop them.

    Removing a feature removes its models, but nothing removes its
    tables: the schema is created with create_all(), which adds what is
    missing and never takes anything away. The job-application form was
    deleted months ago and job_postings, applications and application_eeo
    are still sitting in the database holding whatever was in them.

    Deliberately generic rather than a hardcoded list of three names, so
    the next removed feature is found too — and deliberately not
    automatic, because "a table the models do not mention" is also what a
    half-finished migration looks like. It prints, counts, and waits.
    """
    from sqlalchemy import inspect, text

    # Tables that belong to other tools and are not ours to judge.
    NOT_OURS = {"alembic_version", "spatial_ref_sys"}

    known = set(Base.metadata.tables)
    inspector = inspect(engine)
    present = set(inspector.get_table_names())
    orphans = sorted(present - known - NOT_OURS)

    if not orphans:
        ok("No orphaned tables. Every table is one the application defines.")
        return 0

    print(f"\n  {len(orphans)} table(s) the application no longer defines:\n")
    with engine.begin() as conn:
        for name in orphans:
            try:
                rows = conn.execute(
                    text(f'SELECT COUNT(*) FROM "{name}"')).scalar()
            except Exception:
                rows = "?"
            print(f"    {name:<28} {rows} row(s)")

    print(f"\n  Database: {engine.url.render_as_string(hide_password=True)}")

    if confirm != "--drop":
        print("\n  Nothing has been changed. To drop them:")
        print("    python manage.py prune --drop\n")
        return 0

    typed = input("\n  Type DROP to remove these tables permanently: ")
    if typed.strip() != "DROP":
        warn("Cancelled. Nothing was changed.")
        return 1

    # Two passes: a child table has to go before its parent, and the
    # alphabetical order the inspector gives is not that order.
    remaining = list(orphans)
    for _ in range(3):
        if not remaining:
            break
        failed = []
        for name in remaining:
            try:
                with engine.begin() as conn:
                    conn.execute(text(f'DROP TABLE "{name}"'))
                ok(f"dropped {name}")
            except Exception as exc:
                failed.append(name)
                if _ == 2:
                    fail(f"{name}: {str(exc).splitlines()[0][:120]}")
        remaining = failed

    if remaining:
        fail(f"Could not drop: {', '.join(remaining)}")
        print("    Usually a foreign key from a table not in this list.")
        return 1
    return 0


USAGE = """
Tech Help — admin tool

  python manage.py list                      Show all accounts
  python manage.py whoami                    Guess which account is yours
  python manage.py reset <username>          Set a new password
  python manage.py promote <username> [role] Change role (default: Both/admin)
  python manage.py unlock <username>         Clear a login lockout
  python manage.py create-admin <name> <email>   Make a new admin account
  python manage.py pending                   Show technician requests
  python manage.py invite [role] [username]  Mint an access code
  python manage.py owner list                Show platform owners
  python manage.py owner grant <username>    Grant console access
  python manage.py owner revoke <username>   Remove console access
  python manage.py prune [--drop]            Find tables no longer used

Usernames are unique per company, not globally. If a name exists in
more than one company, add --company "<name>" or use the numeric id
shown by `list`.

Locked out entirely? Start with:  python manage.py list
"""


def main():
    if len(sys.argv) < 2:
        print(USAGE)
        return 0

    cmd, args = sys.argv[1], sys.argv[2:]

    # --company "Globex" disambiguates a username that exists in more than
    # one company. Pulled out here so every command accepts it without each
    # one parsing its own arguments.
    company = ""
    if "--company" in args:
        i = args.index("--company")
        if i + 1 >= len(args):
            fail('--company needs a value, e.g. --company "Globex"')
            return 1
        company = args[i + 1]
        args = args[:i] + args[i + 2:]

    try:
        if cmd == "list":
            return cmd_list() or 0
        if cmd == "whoami":
            return cmd_whoami() or 0
        if cmd == "reset" and len(args) == 1:
            return cmd_reset(args[0], company)
        if cmd == "promote" and len(args) in (1, 2):
            return cmd_promote(*args, company=company)
        if cmd == "unlock" and len(args) == 1:
            return cmd_unlock(args[0], company)
        if cmd == "create-admin" and len(args) == 2:
            return cmd_create_admin(args[0], args[1])
        if cmd == "pending" and not args:
            return cmd_pending()
        if cmd == "invite" and len(args) <= 2:
            return cmd_invite(*args)
        if cmd == "owner" and len(args) <= 2:
            return cmd_owner(*args, company=company)
        if cmd == "prune" and len(args) <= 1:
            return cmd_prune(*args)
    except KeyboardInterrupt:
        print("\n  Cancelled.")
        return 1

    print(USAGE)
    return 1


if __name__ == "__main__":
    sys.exit(main())