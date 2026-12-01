import os, sys, re
os.environ.update(DATABASE_URL="sqlite:////tmp/claude-0/leak.db", DEMO_MODE="true")
sys.path.insert(0, "/home/claude/work/backend")
from fastapi.testclient import TestClient
from database import Base, engine, SessionLocal, cross_org
import seed_demo, main
from models import OrganizationDB, TicketDB, UserDB, AnnouncementDB, ArticleDB

Base.metadata.create_all(bind=engine)
d = SessionLocal(); seed_demo.seed(d); d.close()
c = TestClient(main.app)

def tok(company, user, pw="demo1234"):
    r = c.post("/auth/login", data={"company": company, "username": user, "password": pw})
    assert r.status_code == 200, (company, user, r.status_code, r.text[:120])
    return r.json()["access_token"]

NW = {"Authorization": f"Bearer {tok('Northwind Traders', 'demo.admin')}"}
GX = {"Authorization": f"Bearer {tok('Globex Corporation', 'demo.admin')}"}

print("── 1. the same username in two companies gets two different accounts ──")
print("  northwind/demo.admin org:", c.get("/auth/me", headers=NW).json()["id"])
print("  globex/demo.admin    org:", c.get("/auth/me", headers=GX).json()["id"])
print("  typed loosely ('globex corporation') still resolves:",
      c.post("/auth/login", data={"company":"globex  CORPORATION","username":"demo.admin","password":"demo1234"}).status_code)
print("  wrong company, right password:",
      c.post("/auth/login", data={"company":"Northwind Traders","username":"demo.admin","password":"demo1234"}).status_code,
      "/ nonexistent company:",
      c.post("/auth/login", data={"company":"Acme Inc","username":"demo.admin","password":"demo1234"}).status_code)

print("\n── 2. sweep every GET route as Northwind, look for Globex's data ──")
MARKER = re.compile(r"GLOBEX ONLY|globex\.example", re.I)
gets = sorted({r.path for r in main.app.routes
               if hasattr(r, "methods") and "GET" in r.methods
               and "{" not in r.path})
leaks, checked, skipped = [], 0, []
for path in gets:
    try:
        r = c.get(path, headers=NW)
    except Exception as e:
        skipped.append((path, type(e).__name__)); continue
    if r.status_code != 200:
        skipped.append((path, r.status_code)); continue
    checked += 1
    if MARKER.search(r.text):
        leaks.append(path)
print(f"  {checked} GET routes returned 200 and were scanned")
print(f"  LEAKS: {leaks or 'none ✓'}")
if skipped: print(f"  (not 200, not scanned: {[p for p,_ in skipped][:8]})")

print("\n── 3. direct access to the other company's rows, by id ──")
with cross_org("test setup"):
    s2 = SessionLocal()
    gx_org = s2.query(OrganizationDB).filter_by(slug="globex").first().id
    gx_ticket = s2.query(TicketDB).filter(TicketDB.org_id==gx_org).first().id
    gx_user   = s2.query(UserDB).filter(UserDB.org_id==gx_org).first().id
    gx_ann    = s2.query(AnnouncementDB).filter(AnnouncementDB.org_id==gx_org).first().id
    s2.close()
attempts = [
    ("read a ticket",        lambda: c.get(f"/tickets/{gx_ticket}", headers=NW)),
    ("edit a ticket",        lambda: c.patch(f"/tickets/{gx_ticket}", json={"title":"pwned"}, headers=NW)),
    ("delete a ticket",      lambda: c.delete(f"/tickets/{gx_ticket}", headers=NW)),
    ("comment on a ticket",  lambda: c.post(f"/tickets/{gx_ticket}/comments", json={"body":"hi"}, headers=NW)),
    ("change a user's role", lambda: c.patch(f"/users/{gx_user}/role", json={"role":"Requester"}, headers=NW)),
    ("delete a user",        lambda: c.delete(f"/users/{gx_user}", headers=NW)),
    ("set a user's level",   lambda: c.patch(f"/users/{gx_user}/level", json={"tech_level":"Manager"}, headers=NW)),
    ("retire an announcement", lambda: c.post(f"/announcements/{gx_ann}/retire", headers=NW)),
    ("delete an announcement", lambda: c.delete(f"/announcements/{gx_ann}", headers=NW)),
]
bad = 0
for label, call in attempts:
    r = call()
    ok = r.status_code in (403, 404, 405)
    if r.status_code == 405:
        print(f"  {label:24}: 405 route has no such method — not applicable")
        continue
    if not ok: bad += 1
    print(f"  {label:24}: {r.status_code} {'blocked ✓' if ok else 'LEAK ✗'}")
print(f"  → {bad} successful cross-company operation(s)")

print("\n── 4. what a STOLEN Globex token can reach ──")
# Re-signing with the server's own SECRET_KEY is not a threat model: anyone
# holding the signing key is the server. The realistic case is a valid token
# taken from a Globex user and replayed.
stolen = tok("Globex Corporation", "demo.admin")
SH = {"Authorization": f"Bearer {stolen}"}
tix = c.get("/tickets", headers=SH).json()
users = c.get("/users", headers=SH).json()
print("  tickets visible:", len(tix), "->", sorted({t["title"][:12] for t in tix}))
print("  users visible  :", len(users), "->", sorted(u["name"] for u in users))
print("  reaches Northwind's ticket id 1:", c.get("/tickets/1", headers=SH).status_code)

print("\n── 5. counts a Northwind admin sees ──")
print("  users   :", len(c.get("/users", headers=NW).json()), "(9 northwind, not 12)")
print("  tickets :", len(c.get("/tickets", headers=NW).json()))
print("  articles:", len(c.get("/articles", headers=NW).json()))
print("  and as Globex:", len(c.get("/users", headers=GX).json()), "users,",
      len(c.get("/tickets", headers=GX).json()), "tickets,",
      len(c.get("/articles", headers=GX).json()), "articles")