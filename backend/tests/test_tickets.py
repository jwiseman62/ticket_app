"""The ticket lifecycle, and the rules about who may move it along."""
import pytest # pyright: ignore[reportMissingImports]

from conftest import NORTHWIND


@pytest.fixture
def ticket(client, nw_user):
    """A fresh ticket raised by demo.user, for one test to do as it likes with."""
    r = client.post("/tickets", headers=nw_user, json={
        "title": "Laptop will not wake from sleep",
        "description": "Lid closed overnight, black screen in the morning.",
        "requester": "demo.user",
        "priority": "High",
        "category": "Hardware",
    })
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_raising_a_ticket_sets_its_opening_state(ticket):
    assert ticket["status"] == "Open"
    assert ticket["priority"] == "High"
    assert ticket["requester"] == "demo.user"
    assert ticket["technician"] == "", "a new ticket belongs to nobody yet"
    assert ticket["ref"], "every ticket gets a human-quotable reference"


def test_claiming_puts_your_name_on_it(client, nw_tech, ticket):
    r = client.post(f"/tickets/{ticket['id']}/claim", headers=nw_tech)
    assert r.status_code == 200, r.text
    assert r.json()["technician"] == "demo.tech"


def test_a_requester_cannot_close_their_own_ticket(client, nw_user, ticket):
    """Closing is a judgement about whether the work is done, and the person
    who asked for it is not the one who decides that."""
    r = client.patch(
        f"/tickets/{ticket['id']}/status",
        headers=nw_user, json={"status": "Closed"},
    )
    assert r.status_code == 403, r.text


def test_a_technician_can_close_it(client, nw_tech, ticket):
    r = client.patch(
        f"/tickets/{ticket['id']}/status",
        headers=nw_tech, json={"status": "Closed"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Closed"
    assert r.json()["closed_at"], "closing has to record when"


def test_history_records_every_change_and_never_shrinks(client, nw_tech, ticket):
    """The history is append-only, which is the only reason it is worth
    trusting. If an edit could rewrite it, it would be decoration.

    Each step asserts its own status first. An earlier version of this test
    did not, and quietly counted a 422 as a change that should have been
    logged — the test failed for the right total and the wrong reason.
    """
    tid = ticket["id"]
    start = client.get(f"/tickets/{tid}", headers=nw_tech).json()["history"]

    claimed = client.post(f"/tickets/{tid}/claim", headers=nw_tech)
    assert claimed.status_code == 200, claimed.text

    closed = client.patch(f"/tickets/{tid}/status", headers=nw_tech,
                          json={"status": "Closed"})
    assert closed.status_code == 200, closed.text

    after = client.get(f"/tickets/{tid}", headers=nw_tech).json()["history"]

    assert len(after) > len(start)
    # Nothing that was written is ever rewritten.
    assert after[:len(start)] == start, "existing history entries must not change"
    assert any("Claimed" in line for line in after)
    assert any("Closed" in line for line in after)


def test_deleting_is_reversible(client, northwind, nw_tech, ticket):
    """Deleted means out of the way, not gone. Thirty days to change your
    mind, and only an administrator can make it permanent."""
    tid = ticket["id"]

    assert client.delete(f"/tickets/{tid}", headers=nw_tech).status_code in (200, 204)

    live = client.get("/tickets", headers=nw_tech).json()
    assert tid not in [t["id"] for t in live], "a deleted ticket must leave the queue"

    trash = client.get("/tickets/trash", headers=northwind).json()
    assert tid in [t["id"] for t in trash], "and it must be findable in the trash"

    assert client.post(f"/tickets/{tid}/restore", headers=northwind).status_code == 200
    back = client.get("/tickets", headers=nw_tech).json()
    assert tid in [t["id"] for t in back], "restoring must put it back on the queue"


def test_comments_are_attributed(client, nw_tech, nw_user, ticket):
    tid = ticket["id"]
    r = client.post(f"/tickets/{tid}/comments", headers=nw_tech,
                    json={"body": "Tried a hard reset, no change."})
    assert r.status_code in (200, 201), r.text

    comments = client.get(f"/tickets/{tid}/comments", headers=nw_user).json()
    assert comments[-1]["author"] == "demo.tech"
    assert comments[-1]["body"].startswith("Tried a hard reset")


# ── Who a ticket may be attributed to ───────────────────────────── #
#
# These two were xfail(strict=True) for a while, recording a real gap:
# POST /tickets took `requester` on trust, so anyone could file a ticket
# under a colleague's name or under a name that did not exist. The
# history recorded the true author, but every list, filter and
# notification reads `requester` and showed the wrong person.
#
# Staff filing on behalf of someone is a deliberate workflow, so the fix
# restricts rather than forbids. The tests below pin both halves.

def test_a_ticket_cannot_be_raised_for_a_made_up_person(client, nw_user):
    """An invented requester dangles the moment it is stored."""
    r = client.post("/tickets", headers=nw_user, json={
        "title": "Ticket for somebody who does not exist",
        "description": "...",
        "requester": "nobody.at.all",
        "priority": "Low",
    })
    assert r.status_code in (400, 403, 404, 422), r.text


def test_a_requester_cannot_file_a_ticket_as_somebody_else(client, nw_user):
    r = client.post("/tickets", headers=nw_user, json={
        "title": "Filed under another person's name",
        "description": "...",
        "requester": "demo.admin",
        "priority": "Low",
    })
    assert r.status_code == 403, (
        f"demo.user filed a ticket as demo.admin: {r.text[:200]}"
    )


def test_staff_may_still_file_on_behalf_of_a_real_colleague(client, northwind):
    """The workflow the restriction had to preserve."""
    r = client.post("/tickets", headers=northwind, json={
        "title": "Phoned in by a colleague",
        "description": "Taken down over the phone.",
        "requester": "demo.user",
        "priority": "Low",
    })
    assert r.status_code == 201, r.text
    assert r.json()["requester"] == "demo.user"
    # And the ticket says so, rather than looking self-filed.
    assert any("on behalf of demo.user" in line
               for line in r.json()["history"])


def test_staff_cannot_file_for_someone_who_does_not_exist(client, northwind):
    r = client.post("/tickets", headers=northwind, json={
        "title": "Phoned in by a ghost", "description": "...",
        "requester": "ghost.employee", "priority": "Low",
    })
    assert r.status_code == 422


def test_a_requester_filing_as_themselves_still_works(client, nw_user):
    """The ordinary path, which must not have become harder."""
    r = client.post("/tickets", headers=nw_user, json={
        "title": "My own laptop problem", "description": "...",
        "requester": "demo.user", "priority": "Low",
    })
    assert r.status_code == 201, r.text


def test_a_ticket_cannot_be_assigned_to_a_made_up_technician(client, northwind):
    r = client.post("/tickets", headers=northwind, json={
        "title": "Assigned to nobody real", "description": "...",
        "requester": "demo.user", "technician": "not.a.person",
        "priority": "Low",
    })
    assert r.status_code == 422


def test_a_ticket_cannot_be_assigned_to_a_requester(client, northwind):
    """An assignee who cannot work tickets is an assignee who never looks."""
    r = client.post("/tickets", headers=northwind, json={
        "title": "Assigned to a requester", "description": "...",
        "requester": "demo.user", "technician": "demo.user",
        "priority": "Low",
    })
    assert r.status_code == 422


def test_unassigned_is_still_allowed(client, northwind):
    r = client.post("/tickets", headers=northwind, json={
        "title": "Nobody on it yet", "description": "...",
        "requester": "demo.user", "technician": "", "priority": "Low",
    })
    assert r.status_code == 201, r.text
    assert r.json()["technician"] == ""


def test_update_cannot_reattribute_to_a_made_up_person(client, northwind):
    created = client.post("/tickets", headers=northwind, json={
        "title": "Will be edited", "description": "...",
        "requester": "demo.user", "priority": "Low",
    }).json()

    body = {k: created.get(k) or "" for k in
            ("title", "description", "status", "priority", "requester",
             "technician", "due_date", "category")}
    body["requester"] = "nobody.at.all"
    r = client.put(f"/tickets/{created['id']}", headers=northwind, json=body)
    assert r.status_code == 422, r.text


def test_update_that_leaves_the_requester_alone_still_saves(client, northwind):
    """Validation applies to changes, not to every save."""
    created = client.post("/tickets", headers=northwind, json={
        "title": "Edited without touching the requester",
        "description": "...", "requester": "demo.user", "priority": "Low",
    }).json()

    body = {k: created.get(k) or "" for k in
            ("title", "description", "status", "priority", "requester",
             "technician", "due_date", "category")}
    body["title"] = "Retitled only"
    r = client.put(f"/tickets/{created['id']}", headers=northwind, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Retitled only"