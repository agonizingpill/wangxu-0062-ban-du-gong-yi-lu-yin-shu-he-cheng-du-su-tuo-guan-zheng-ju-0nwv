"""Concurrency: withdrawal and signing are serialized on the grant row lock.

The rule requires withdrawal and ticket signing to be committed together in the
sense that a withdrawal landing first forces reselection, while a ticket signed
first is retained but marked non-shippable once its grant is later withdrawn.
"""
import os
import threading

import psycopg
import pytest

from core.errors import DomainError
from domain import chapter_ticket, synthetic_license
from tests import factories as f

NORMAL, SPIKE, FIXED_MS = 12, 30, 12000


def _connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=psycopg.rows.dict_row)


def _prepare(conn):
    f.make_edition(conn)
    chapter = f.make_chapter(conn)
    f.make_references(conn)
    f.make_windows(conn, chapter, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    f.screen(conn, chapter["code"])
    edit = f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)
    conn.commit()
    return chapter, edit


def test_withdrawal_first_forces_deferred_signing(users):
    setup = _connect()
    chapter, edit = _prepare(setup)
    setup.close()
    grant_ref = f"GRANT-{edit['code']}"

    withdrawer = _connect()
    signer = _connect()
    barrier = threading.Event()
    outcomes = {}

    def withdraw():
        # Lock the chapter row first (as the signing transaction would), then
        # revoke the grant while the signer is waiting on the same chapter.
        withdrawer.execute("SELECT * FROM source_chapters WHERE code=%s FOR UPDATE", (chapter["code"],))
        barrier.set()
        synthetic_license.revoke(withdrawer, edit["code"], grant_ref, "admin")
        withdrawer.commit()

    thread = threading.Thread(target=withdraw)
    thread.start()
    barrier.wait()
    try:
        # Signing blocks until the withdrawal commits, then recomputes and defers.
        result = chapter_ticket.request_ticket(
            signer, chapter["code"],
            chapter_ticket.ChapterTicketInput(request_ref="REQ-CONC-1", ticket_ref="T-CONC-1"),
            "admin",
        )
        outcomes["sign"] = result["status"]
        signer.commit()
    finally:
        thread.join()
        signer.close()
        withdrawer.close()

    assert outcomes["sign"] == "deferred"
    check = _connect()
    assert check.execute("SELECT count(*) AS n FROM chapter_correction_tickets").fetchone()["n"] == 0
    check.close()


def test_signing_first_then_withdraw_keeps_ticket_and_blocks_shipping(users):
    setup = _connect()
    chapter, edit = _prepare(setup)
    setup.close()
    grant_ref = f"GRANT-{edit['code']}"

    signer = _connect()
    signed = chapter_ticket.request_ticket(
        signer, chapter["code"],
        chapter_ticket.ChapterTicketInput(request_ref="REQ-CONC-2", ticket_ref="T-CONC-2"),
        "admin",
    )
    signer.commit()
    signer.close()
    assert signed["shipping_allowed"] is True

    withdrawer = _connect()
    synthetic_license.revoke(withdrawer, edit["code"], grant_ref, "admin")
    withdrawer.commit()
    withdrawer.close()

    reader = _connect()
    view = chapter_ticket.read_ticket(reader, chapter["code"])
    reader.close()
    assert view["shipping_allowed"] is False
    assert view["revoked_grants"] == [grant_ref]
    assert view["ticket"]["ticket_ref"] == "T-CONC-2"


def test_parallel_signing_attempts_share_one_chapter_lock(users):
    setup = _connect()
    chapter, edit = _prepare(setup)
    setup.close()

    first = _connect()
    second = _connect()
    errors = []

    first.execute("SELECT * FROM source_chapters WHERE code=%s FOR UPDATE", (chapter["code"],))

    def contend():
        try:
            chapter_ticket.request_ticket(
                second, chapter["code"],
                chapter_ticket.ChapterTicketInput(request_ref="REQ-CONC-3", ticket_ref="T-CONC-3"),
                "admin",
            )
            second.commit()
        except DomainError as exc:
            errors.append(exc)
        finally:
            second.close()

    thread = threading.Thread(target=contend)
    thread.start()
    # Hold the lock briefly, then sign from the first connection.
    chapter_ticket.request_ticket(
        first, chapter["code"],
        chapter_ticket.ChapterTicketInput(request_ref="REQ-CONC-3", ticket_ref="T-CONC-3"),
        "admin",
    )
    first.commit()
    first.close()
    thread.join()

    audit = _connect()
    tickets = audit.execute("SELECT count(*) AS n FROM chapter_correction_tickets").fetchone()["n"]
    requests = audit.execute("SELECT count(*) AS n FROM chapter_ticket_requests").fetchone()["n"]
    audit.close()
    assert tickets == 1
    assert requests == 1
