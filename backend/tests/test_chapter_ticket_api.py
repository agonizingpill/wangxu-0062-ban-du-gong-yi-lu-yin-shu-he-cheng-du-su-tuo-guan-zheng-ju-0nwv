"""End-to-end HTTP coverage for the whole-chapter correction ticket flow."""
import hashlib

from tests import factories as f


def _digest(seed):
    return hashlib.sha256(seed.encode()).hexdigest()


def _seed_chapter(conn):
    """Build a screened chapter with a repairable anomaly directly via domain modules."""
    f.make_edition(conn)
    row = f.make_chapter(conn)
    f.make_references(conn)
    f.make_windows(conn, row, [12, 12, 12, 30, 12, 12, 12, 12])
    f.screen(conn, row["code"])
    edit = f.full_edit_stack(conn, row, 4, rendered_ms=12000)
    return row, edit


def test_full_chapter_ticket_flow_over_http(users, client, auth):
    conn = users
    chapter, edit = _seed_chapter(conn)
    admin = auth("admin")
    viewer = auth("viewer")

    # Preview is available to any authenticated role.
    preview = client.get(f"/chapters/{chapter['code']}/assembly", headers=viewer)
    assert preview.status_code == 200
    assert preview.json()["status"] == "feasible"
    assert preview.json()["replacement_count"] == 1

    payload = {"request_ref": "REQUEST-HTTP-1", "ticket_ref": "TICKET-HTTP-1"}
    signed = client.post(f"/chapters/{chapter['code']}/chapter-ticket", json=payload, headers=admin)
    assert signed.status_code == 200, signed.text
    body = signed.json()
    assert body["shipping_allowed"] is True
    assert body["ticket"]["ticket_ref"] == "TICKET-HTTP-1"

    # Lookup endpoints expose the assembly decision, judgment and credentials.
    ticket_view = client.get(f"/chapters/{chapter['code']}/chapter-ticket", headers=viewer)
    assert ticket_view.status_code == 200
    manifest = ticket_view.json()["ticket"]["details"]["manifest"]
    assert manifest["chapter"] == chapter["code"]
    replaced = next(d for d in manifest["decisions"] if d["seq"] == 4)
    assert replaced["source"] == "synthetic"
    assert replaced["grant_ref"] == f"GRANT-{edit['code']}"
    assert replaced["vault_slip"] == f"VAULT-{edit['code']}"

    request_view = client.get("/chapter-ticket-requests/REQUEST-HTTP-1", headers=viewer)
    assert request_view.status_code == 200
    assert request_view.json()["ticket"]["ticket_ref"] == "TICKET-HTTP-1"

    # Idempotent retry returns the same ticket.
    retry = client.post(f"/chapters/{chapter['code']}/chapter-ticket", json=payload, headers=admin)
    assert retry.status_code == 200
    assert retry.json()["ticket"]["ticket_ref"] == "TICKET-HTTP-1"


def test_withdrawal_after_signing_flips_shipping_flag_over_http(users, client, auth):
    conn = users
    chapter, edit = _seed_chapter(conn)
    admin = auth("admin")
    client.post(
        f"/chapters/{chapter['code']}/chapter-ticket",
        json={"request_ref": "REQUEST-HTTP-2", "ticket_ref": "TICKET-HTTP-2"},
        headers=admin,
    )
    withdraw = client.post(f"/edits/{edit['code']}/grants/GRANT-{edit['code']}/withdraw", headers=admin)
    assert withdraw.status_code == 200
    view = client.get(f"/chapters/{chapter['code']}/chapter-ticket", headers=auth("viewer")).json()
    assert view["shipping_allowed"] is False
    assert view["revoked_grants"] == [f"GRANT-{edit['code']}"]


def test_rbac_and_authentication_are_enforced(users, client, auth):
    conn = users
    chapter, _edit = _seed_chapter(conn)
    payload = {"request_ref": "REQUEST-HTTP-3", "ticket_ref": "TICKET-HTTP-3"}

    # Anonymous requests are rejected.
    assert client.get(f"/chapters/{chapter['code']}/assembly").status_code == 401
    # Viewer and operator cannot sign tickets.
    assert client.post(
        f"/chapters/{chapter['code']}/chapter-ticket", json=payload, headers=auth("viewer")
    ).status_code == 403
    assert client.post(
        f"/chapters/{chapter['code']}/chapter-ticket", json=payload, headers=auth("operator")
    ).status_code == 403


def test_deferred_chapter_returns_decision_without_ticket(users, client, auth):
    conn = users
    f.make_edition(conn)
    chapter = f.make_chapter(conn)
    f.make_references(conn)
    f.make_windows(conn, chapter, [12, 12, 12, 30, 12, 12, 12, 12])
    f.screen(conn, chapter["code"])  # anomaly, but no replacement edit at all

    response = client.post(
        f"/chapters/{chapter['code']}/chapter-ticket",
        json={"request_ref": "REQUEST-HTTP-4", "ticket_ref": "TICKET-HTTP-4"},
        headers=auth("admin"),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "deferred"
    assert client.get(
        "/chapter-ticket-requests/REQUEST-HTTP-4", headers=auth("viewer")
    ).json()["status"] == "deferred"
    assert client.get(f"/chapters/{chapter['code']}/chapter-ticket", headers=auth("viewer")).status_code == 404
