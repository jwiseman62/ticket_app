"""Paging the ticket queue.

The endpoint used to return every ticket in the company as a bare JSON
array, filtered in Python. It now returns one page plus a total, and
filters and sorts in SQL. Three things need pinning:

  * the filters still mean exactly what they meant when they were a
    Python loop — this is a rewrite of logic people depend on, and
    "faster but subtly different" is worse than slow;
  * walking the pages visits every row exactly once, which is a
    property of the SORT, not of the paging;
  * `total` counts the filtered set rather than the page, because a
    pager that cannot see past its own page is not a pager.
"""
import pytest

from conftest import NORTHWIND


@pytest.fixture
def many(client, northwind):
    """Enough tickets that paging is visible: three pages at the default."""
    made = []
    for i in range(120):
        r = client.post("/tickets", headers=northwind, json={
            "title": f"Paging ticket {i:03d}",
            "description": "generated for the pagination tests",
            "requester": "demo.user",
            "priority": ["High", "Medium", "Low"][i % 3],
            "status": ["Open", "In Progress"][i % 2],
        })
        assert r.status_code == 201, r.text
        made.append(r.json()["id"])
    yield made

    for tid in made:
        client.delete(f"/tickets/{tid}", headers=northwind)


def page(client, headers, **params):
    return client.get("/tickets", headers=headers, params=params).json()


# ── Shape ───────────────────────────────────────────────────────── #

def test_the_response_carries_a_total_not_just_rows(client, northwind, many):
    body = page(client, northwind)
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert len(body["items"]) == 50
    assert body["total"] >= 120


def test_the_page_size_is_capped(client, northwind):
    """Otherwise ?limit=1000000 reinstates the problem being fixed."""
    assert client.get("/tickets", headers=northwind,
                      params={"limit": 500}).status_code == 422
    assert client.get("/tickets", headers=northwind,
                      params={"limit": 0}).status_code == 422
    assert client.get("/tickets", headers=northwind,
                      params={"offset": -1}).status_code == 422


def test_total_counts_the_filtered_set_not_the_page(client, northwind, many):
    everything = page(client, northwind)["total"]
    open_only = page(client, northwind, status_filter="Open")

    assert open_only["total"] < everything
    assert len(open_only["items"]) <= open_only["limit"]
    assert all(t["status"] == "Open" for t in open_only["items"])


# ── Walking the pages ───────────────────────────────────────────── #

def test_paging_visits_every_row_exactly_once(client, northwind, many):
    """The test that justifies the id tiebreak in the ORDER BY.

    Sorted by priority alone, tickets sharing a priority have no
    defined order, and the database is free to return them differently
    for each page — so a row can appear on two pages while another is
    never returned at all. The bug looks like "sometimes a ticket is
    missing" and is close to impossible to reproduce by hand.
    """
    for sort in ("id", "priority", "status", "due_date", "stale"):
        seen, offset = [], 0
        while True:
            body = page(client, northwind, sort=sort, limit=25, offset=offset)
            if not body["items"]:
                break
            seen.extend(t["id"] for t in body["items"])
            offset += 25
            assert offset <= body["total"] + 25, "paging did not terminate"

        assert len(seen) == len(set(seen)), (
            f"sort={sort} returned the same ticket on more than one page")
        assert len(seen) == body["total"], (
            f"sort={sort} visited {len(seen)} rows but reported "
            f"{body['total']}")


def test_an_empty_page_past_the_end_is_not_an_error(client, northwind, many):
    body = page(client, northwind, offset=10_000)
    assert body["items"] == []
    assert body["total"] >= 120


# ── Sorting ─────────────────────────────────────────────────────── #

def test_priority_sorts_by_urgency_not_alphabetically(client, northwind, many):
    """High, Medium, Low — not High, Low, Medium."""
    items = page(client, northwind, sort="priority", limit=50)["items"]
    assert items[0]["priority"] == "High"

    rank = {"High": 0, "Medium": 1, "Low": 2}
    ranks = [rank[t["priority"]] for t in items]
    assert ranks == sorted(ranks)


def test_direction_reverses_it(client, northwind, many):
    first = page(client, northwind, sort="id", direction="asc")["items"][0]
    last = page(client, northwind, sort="id", direction="desc")["items"][0]
    assert first["id"] < last["id"]


def test_an_unknown_sort_falls_back_rather_than_failing(client, northwind):
    """A stale bookmark should not be a 500."""
    body = page(client, northwind, sort="favourite_colour")
    assert isinstance(body["items"], list)


# ── The filters still mean what they meant ──────────────────────── #

def test_search_still_matches_across_fields(client, northwind, many):
    body = page(client, northwind, search="paging ticket 00")
    assert body["total"] >= 10
    assert all("Paging ticket 00" in t["title"] for t in body["items"])


def test_search_is_case_insensitive(client, northwind, many):
    lower = page(client, northwind, search="paging ticket 001")["total"]
    upper = page(client, northwind, search="PAGING TICKET 001")["total"]
    assert lower == upper == 1


def test_search_matches_the_requester_too(client, northwind, many):
    """The haystack was title + requester + technician + description."""
    assert page(client, northwind, search="demo.user")["total"] >= 120


def test_my_tickets_means_raised_by_me(client, nw_user, many):
    body = page(client, nw_user, view="My Tickets")
    assert body["total"] >= 120
    assert all(t["requester"] == "demo.user" for t in body["items"])


def test_unassigned_means_no_technician(client, northwind, many):
    body = page(client, northwind, view="Unassigned")
    assert all(not (t["technician"] or "").strip() for t in body["items"])


def test_priority_filter_and_status_filter_combine(client, northwind, many):
    body = page(client, northwind, status_filter="Open",
                priority_filter="High")
    assert body["total"] >= 1
    for t in body["items"]:
        assert t["status"] == "Open"
        assert t["priority"] == "High"


def test_closed_tickets_are_hidden_until_explicitly_asked_for(
        client, northwind, many):
    """The archive grace rule, which used to live in the Python loop."""
    tid = many[0]
    detail = client.get(f"/tickets/{tid}", headers=northwind).json()
    body = {k: detail.get(k) or "" for k in
            ("title", "description", "status", "priority", "requester",
             "technician", "due_date", "category")}
    body["status"] = "Closed"
    assert client.put(f"/tickets/{tid}", headers=northwind,
                      json=body).status_code == 200

    # Freshly closed, so still inside the grace period and still listed.
    listed = page(client, northwind, limit=200)
    assert tid in [t["id"] for t in listed["items"]]

    # And asking for Closed explicitly returns it regardless.
    closed = page(client, northwind, status_filter="Closed", limit=200)
    assert tid in [t["id"] for t in closed["items"]]


# ── The export is not paged ─────────────────────────────────────── #

def test_the_csv_export_still_returns_everything(client, northwind, many):
    """A page would be the wrong answer to "export my tickets"."""
    r = client.get("/tickets/export/csv", headers=northwind)
    assert r.status_code == 200
    lines = [ln for ln in r.text.splitlines() if ln.strip()]
    assert len(lines) > 120, "the export looks paginated"
    assert lines[0].startswith("reference,")


def test_the_csv_export_honours_filters(client, northwind, many):
    r = client.get("/tickets/export/csv", headers=northwind,
                   params={"status_filter": "Open"})
    assert r.status_code == 200
    assert "Paging ticket" in r.text


# ── Stats agree with the list ───────────────────────────────────── #

def test_stats_and_the_list_report_the_same_total(client, northwind, many):
    """Both were rewritten from the same Python loop into SQL.

    If they disagree, one of the two rewrites is wrong, and the
    dashboard will show a number that contradicts the rows beneath it.
    """
    stats = client.get("/stats", headers=northwind).json()
    listed = page(client, northwind)
    assert stats["total"] == listed["total"]


def test_stats_breakdowns_sum_to_the_total(client, northwind, many):
    stats = client.get("/stats", headers=northwind).json()
    assert sum(stats["by_status"].values()) == stats["total"]
    assert sum(stats["by_priority"].values()) == stats["total"]
    # Every expected key is present even at zero, so a chart does not
    # lose a bar when a status happens to be empty.
    assert set(stats["by_status"]) == {"Open", "In Progress", "Closed"}
    assert set(stats["by_priority"]) == {"High", "Medium", "Low"}