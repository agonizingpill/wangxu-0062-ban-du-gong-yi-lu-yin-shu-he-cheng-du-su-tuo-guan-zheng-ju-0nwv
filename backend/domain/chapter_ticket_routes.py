"""Whole-chapter assembly preview and one correction ticket per chapter."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import chapter_assembly, chapter_ticket, edition_catalog as cat

router = APIRouter(tags=["Chapter-wide correction tickets"])


@router.get("/chapters/{code}/assembly")
def preview(code: cat.Code, _user=Depends(allow())):
    with transaction() as conn:
        cat.chapter(conn, code)
        return chapter_assembly.evaluate(conn, code)


@router.post("/chapters/{code}/chapter-ticket")
def sign(code: cat.Code, data: chapter_ticket.ChapterTicketInput, user=Depends(allow("admin"))):
    with transaction() as conn:
        return chapter_ticket.request_ticket(conn, code, data, user["username"])


@router.get("/chapters/{code}/chapter-ticket")
def inspect(code: cat.Code, _user=Depends(allow())):
    with transaction() as conn:
        cat.chapter(conn, code)
        return chapter_ticket.read_ticket(conn, code)


@router.get("/chapter-ticket-requests/{request_ref}")
def request_status(request_ref: cat.Code, _user=Depends(allow())):
    with transaction() as conn:
        return chapter_ticket.read_request(conn, request_ref)
