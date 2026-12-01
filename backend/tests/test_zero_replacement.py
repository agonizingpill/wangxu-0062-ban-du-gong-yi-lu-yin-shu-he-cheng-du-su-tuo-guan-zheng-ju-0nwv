"""Zero-replacement assemblies: a chapter already within band needs no edit."""
from domain import chapter_ticket
from tests import factories as f


def test_clean_chapter_signs_zero_replacement_ticket(users):
    conn = users
    f.make_edition(conn)
    chapter = f.make_chapter(conn)
    f.make_references(conn)
    f.make_windows(conn, chapter, [12] * 8)
    f.screen(conn, chapter["code"])

    result = chapter_ticket.request_ticket(
        conn,
        chapter["code"],
        chapter_ticket.ChapterTicketInput(request_ref="REQUEST-CLEAN", ticket_ref="TICKET-CLEAN"),
        "admin",
    )
    assert result["shipping_allowed"] is True
    ticket = result["ticket"]
    assert ticket["verified_grants"] == []
    assert ticket["source_vaults"] == []
    decisions = ticket["details"]["manifest"]["decisions"]
    assert all(decision["source"] == "original" for decision in decisions)
    assert all(decision["within_band"] for decision in decisions[2:])
