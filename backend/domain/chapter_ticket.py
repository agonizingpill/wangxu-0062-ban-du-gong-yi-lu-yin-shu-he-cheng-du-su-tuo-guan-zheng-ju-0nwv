"""Sign one correction ticket for a whole chapter after the assembly passes.

Withdrawal and signing are committed together. The assembly is recomputed inside
the signing transaction while the relevant grants are locked, so a withdrawal
that lands first forces a fresh selection; if the grant bound to an already
signed ticket is withdrawn later the ticket stays readable but is no longer
shippable. A repeated signing request never emits a second ticket.
"""
from pydantic import BaseModel
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import chapter_assembly as assembly
from domain.edition_catalog import Code


class ChapterTicketInput(BaseModel):
    request_ref: Code
    ticket_ref: Code


def _replay(conn, request):
    if request["result"] == "issued":
        ticket = conn.execute(
            "SELECT * FROM chapter_correction_tickets WHERE chapter=%s", (request["chapter_ticket"],)
        ).fetchone()
        return _ticket_view(conn, ticket)
    return {"status": "deferred", "request_ref": request["request_ref"], "reason": request["reason"]}


def _shipping_grants(conn, chapter):
    rows = conn.execute(
        "SELECT DISTINCT g.ref, g.revoked_by "
        "FROM chapter_correction_tickets t CROSS JOIN LATERAL unnest(t.verified_grants) AS grant_ref(ref) "
        "JOIN synthetic_grants g ON g.ref=grant_ref.ref WHERE t.chapter=%s",
        (chapter,),
    ).fetchall()
    return rows


def _ticket_view(conn, ticket):
    grant_rows = _shipping_grants(conn, ticket["chapter"])
    revoked = [row["ref"] for row in grant_rows if row["revoked_by"] is not None]
    return {
        "ticket": ticket,
        "shipping_allowed": not revoked,
        "revoked_grants": revoked,
    }


def request_ticket(conn, chapter_code, data, actor):
    chapter = conn.execute("SELECT * FROM source_chapters WHERE code=%s FOR UPDATE", (chapter_code,)).fetchone()
    if chapter is None:
        raise DomainError(404, "Audiobook chapter not registered")

    existing = conn.execute(
        "SELECT * FROM chapter_ticket_requests WHERE request_ref=%s FOR UPDATE", (data.request_ref,)
    ).fetchone()
    if existing is not None:
        if existing["chapter"] != chapter_code or existing["ticket_ref"] != data.ticket_ref:
            raise DomainError(409, "Request ref is already bound to another chapter ticket request")
        return _replay(conn, existing)

    duplicate_ticket = conn.execute(
        "SELECT 1 FROM chapter_ticket_requests WHERE ticket_ref=%s", (data.ticket_ref,)
    ).fetchone()
    if duplicate_ticket:
        raise DomainError(409, "Ticket ref already used by another correction request")

    legacy = conn.execute(
        "SELECT 1 FROM correction_tickets ct JOIN synthetic_edits e ON ct.edit=e.code WHERE e.chapter=%s",
        (chapter_code,),
    ).fetchone()
    if legacy:
        raise DomainError(409, "Chapter already carries single-window correction tickets")
    signed = conn.execute(
        "SELECT 1 FROM chapter_correction_tickets WHERE chapter=%s", (chapter_code,)
    ).fetchone()
    if signed:
        raise DomainError(409, "Chapter already carries a whole-chapter correction ticket; withdraw grants instead")

    evaluation = assembly.evaluate(conn, chapter_code)
    if evaluation["status"] != "feasible":
        conn.execute(
            "INSERT INTO chapter_ticket_requests(request_ref,chapter,ticket_ref,result,reason,requested_by) "
            "VALUES (%s,%s,%s,'deferred',%s,%s)",
            (data.request_ref, chapter_code, data.ticket_ref, evaluation["reason"], actor),
        )
        return {"status": "deferred", "request_ref": data.request_ref, "reason": evaluation["reason"],
                "replacement_count": evaluation.get("replacement_count"),
                "tie_count": evaluation.get("tie_count")}

    body = assembly.manifest_body(chapter_code, evaluation)
    manifest = assembly.digest_of(body)
    conn.execute(
        "INSERT INTO chapter_correction_plans(chapter,request_ref,training_digest,threshold,"
        "replacement_count,window_decisions,manifest_sha256,decided_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (chapter_code, data.request_ref, evaluation["training_digest"], evaluation["threshold"],
         evaluation["replacement_count"], Jsonb(body["decisions"]), manifest, actor),
    ).fetchone()

    chosen = [decision for decision in evaluation["decisions"] if decision["source"] == "synthetic"]
    grants = [decision["grant_ref"] for decision in chosen]
    vaults = [decision["vault_slip"] for decision in chosen]
    details = {"manifest": body, "tickets_covered": "whole_chapter"}
    ticket = conn.execute(
        "INSERT INTO chapter_correction_tickets(chapter,plan,ticket_ref,request_ref,verified_grants,"
        "source_vaults,manifest_sha256,details,approved_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (chapter_code, chapter_code, data.ticket_ref, data.request_ref, grants, vaults,
         manifest, Jsonb(details), actor),
    ).fetchone()
    conn.execute(
        "INSERT INTO chapter_ticket_requests(request_ref,chapter,ticket_ref,result,chapter_ticket,"
        "requested_by) VALUES (%s,%s,%s,'issued',%s,%s)",
        (data.request_ref, chapter_code, data.ticket_ref, chapter_code, actor),
    )
    return _ticket_view(conn, ticket)


def read_ticket(conn, chapter_code):
    ticket = conn.execute(
        "SELECT * FROM chapter_correction_tickets WHERE chapter=%s", (chapter_code,)
    ).fetchone()
    if ticket is None:
        raise DomainError(404, "Chapter correction ticket not signed")
    return _ticket_view(conn, ticket)


def read_request(conn, request_ref):
    request = conn.execute(
        "SELECT * FROM chapter_ticket_requests WHERE request_ref=%s", (request_ref,)
    ).fetchone()
    if request is None:
        raise DomainError(404, "Correction request not found")
    if request["result"] == "issued":
        ticket = conn.execute(
            "SELECT * FROM chapter_correction_tickets WHERE chapter=%s", (request["chapter_ticket"],)
        ).fetchone()
        view = _ticket_view(conn, ticket)
        view["request_ref"] = request_ref
        return view
    return {"status": "deferred", "request_ref": request_ref, "chapter": request["chapter"],
            "ticket_ref": request["ticket_ref"], "reason": request["reason"]}
