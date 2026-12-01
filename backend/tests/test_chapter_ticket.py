"""Whole-chapter ticket signing, idempotency, withdrawal and lookup rules."""
import pytest

from core.errors import DomainError
from domain import chapter_assembly, chapter_ticket, publisher_ticket, synthetic_license
from tests import factories as f

NORMAL, SPIKE, FIXED_MS = 12, 30, 12000


def _reparable_chapter(conn, chapter="CHAPTER-T1", words=None):
    f.make_edition(conn)
    row = f.make_chapter(conn, code=chapter)
    f.make_references(conn)
    f.make_windows(conn, row, words or [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    f.screen(conn, chapter)
    return row


def _payload(request="REQUEST-1", ticket="TICKET-1"):
    return chapter_ticket.ChapterTicketInput(request_ref=request, ticket_ref=ticket)


def test_sign_ticket_for_passing_chapter_records_manifest_and_vouchers(users):
    conn = users
    chapter = _reparable_chapter(conn)
    edit = f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    result = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")

    assert result["shipping_allowed"] is True
    assert result["revoked_grants"] == []
    ticket = result["ticket"]
    assert ticket["ticket_ref"] == "TICKET-1"
    assert ticket["verified_grants"] == ["GRANT-EDIT-CHAPTER-T1-4"]
    assert ticket["source_vaults"] == [f"VAULT-{edit['code']}"]
    assert len(ticket["manifest_sha256"]) == 64
    # The stored manifest must match a recomputation over the same decisions.
    plan = conn.execute("SELECT * FROM chapter_correction_plans WHERE chapter=%s", (chapter["code"],)).fetchone()
    assert plan["manifest_sha256"] == ticket["manifest_sha256"]
    decisions = plan["window_decisions"]
    body = chapter_assembly.manifest_body(chapter["code"], {
        "training_digest": plan["training_digest"], "threshold": plan["threshold"],
        "replacement_count": plan["replacement_count"], "decisions": decisions,
    })
    assert chapter_assembly.digest_of(body) == plan["manifest_sha256"]


def test_retry_with_same_request_ref_does_not_emit_a_second_ticket(users):
    conn = users
    chapter = _reparable_chapter(conn)
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    first = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    second = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")

    assert first["ticket"]["ticket_ref"] == second["ticket"]["ticket_ref"]
    assert conn.execute("SELECT count(*) FROM chapter_correction_tickets").fetchone()["count"] == 1
    assert conn.execute("SELECT count(*) FROM chapter_ticket_requests").fetchone()["count"] == 1


def test_reused_request_ref_with_different_payload_is_rejected(users):
    conn = users
    chapter = _reparable_chapter(conn)
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    with pytest.raises(DomainError) as exc:
        chapter_ticket.request_ticket(conn, chapter["code"], _payload(ticket="TICKET-OTHER"), "admin")
    assert exc.value.status == 409


def test_second_signing_for_an_already_ticketed_chapter_is_rejected(users):
    conn = users
    chapter = _reparable_chapter(conn)
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    with pytest.raises(DomainError) as exc:
        chapter_ticket.request_ticket(conn, chapter["code"], _payload("REQUEST-2", "TICKET-2"), "admin")
    assert exc.value.status == 409
    assert "whole-chapter correction ticket" in exc.value.detail.lower()


def test_infeasible_chapter_is_deferred_and_replayed_without_a_ticket(users):
    conn = users
    chapter = _reparable_chapter(conn)  # anomaly present but no usable edit
    result = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert result["status"] == "deferred"
    assert conn.execute("SELECT count(*) FROM chapter_correction_tickets").fetchone()["count"] == 0
    request = conn.execute("SELECT * FROM chapter_ticket_requests WHERE request_ref='REQUEST-1'").fetchone()
    assert request["result"] == "deferred"

    replay = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert replay["status"] == "deferred"
    assert replay["reason"] == request["reason"]
    assert conn.execute("SELECT count(*) FROM chapter_ticket_requests").fetchone()["count"] == 1


def test_tied_assembly_is_deferred(users):
    conn = users
    chapter = _reparable_chapter(conn)
    edit_a = f.make_edit(conn, chapter, 4, rendered_ms=FIXED_MS, code="EDIT-A", clip="CLIP-A")
    edit_b = f.make_edit(conn, chapter, 4, rendered_ms=FIXED_MS, code="EDIT-B", clip="CLIP-B")
    for edit in (edit_a, edit_b):
        f.make_retention(conn, edit)
        f.make_grant(conn, edit)
    result = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert result["status"] == "deferred"
    assert result["tie_count"] == 2
    assert conn.execute("SELECT count(*) FROM chapter_correction_tickets").fetchone()["count"] == 0


def test_withdrawing_before_signing_forces_reselection_and_defers(users):
    conn = users
    chapter = _reparable_chapter(conn)
    edit = f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    # Withdrawal lands before the signing transaction recomputes the assembly.
    synthetic_license.revoke(conn, edit["code"], f"GRANT-{edit['code']}", "admin")
    result = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert result["status"] == "deferred"
    assert conn.execute("SELECT count(*) FROM chapter_correction_tickets").fetchone()["count"] == 0


def test_withdrawing_after_signing_keeps_ticket_but_blocks_shipping(users):
    conn = users
    chapter = _reparable_chapter(conn)
    edit = f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    grant_ref = f"GRANT-{edit['code']}"
    signed = chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert signed["shipping_allowed"] is True

    synthetic_license.revoke(conn, edit["code"], grant_ref, "admin")
    view = chapter_ticket.read_ticket(conn, chapter["code"])
    assert view["shipping_allowed"] is False
    assert view["revoked_grants"] == [grant_ref]
    # The ticket row itself is retained, not deleted.
    assert view["ticket"]["ticket_ref"] == "TICKET-1"

    request_view = chapter_ticket.read_request(conn, "REQUEST-1")
    assert request_view["shipping_allowed"] is False
    assert request_view["revoked_grants"] == [grant_ref]


def test_lookup_returns_assembly_decisions_and_credentials(users):
    conn = users
    chapter = _reparable_chapter(conn)
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    view = chapter_ticket.read_ticket(conn, chapter["code"])
    manifest = view["ticket"]["details"]["manifest"]
    assert manifest["chapter"] == chapter["code"]
    sources = {d["seq"]: d["source"] for d in manifest["decisions"]}
    assert sources[1] == "original" and sources[2] == "original"
    assert sources[4] == "synthetic"
    replaced = next(d for d in manifest["decisions"] if d["seq"] == 4)
    assert replaced["grant_ref"] and replaced["vault_slip"] and replaced["clip_sha256"]
    assert all(d["within_band"] for d in manifest["decisions"][2:])


def test_legacy_single_window_ticket_blocks_chapter_ticket(users):
    conn = users
    chapter = _reparable_chapter(conn)
    edit = f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    publisher_ticket.issue(
        conn, edit, publisher_ticket.TicketInput(ticket_ref="LEGACY-1", verified_grant=f"GRANT-{edit['code']}"),
        "admin",
    )
    with pytest.raises(DomainError) as exc:
        chapter_ticket.request_ticket(conn, chapter["code"], _payload(), "admin")
    assert exc.value.status == 409


def test_unknown_request_and_unsigned_ticket_are_404(users):
    conn = users
    chapter = _reparable_chapter(conn)
    with pytest.raises(DomainError) as exc_request:
        chapter_ticket.read_request(conn, "REQUEST-MISSING")
    assert exc_request.value.status == 404
    with pytest.raises(DomainError) as exc_ticket:
        chapter_ticket.read_ticket(conn, chapter["code"])
    assert exc_ticket.value.status == 404
