"""Test data builders that drive the real domain modules."""
import hashlib

from domain import (
    chapter_review,
    edition_catalog as cat,
    original_windows,
    patch_proposal,
    reference_takes,
    retention_vault,
    synthetic_license,
)


def digest(seed):
    return hashlib.sha256(seed.encode()).hexdigest()


def make_edition(conn, code="BOOK-T1", title="Test edition title", voice="calm narrator"):
    return cat.add(conn, cat.EditionInput(code=code, title=title, voice_style=voice))


def make_chapter(conn, code="CHAPTER-T1", edition="BOOK-T1", chapter_no=1):
    return cat.new_chapter(
        conn, cat.ChapterInput(code=code, edition=edition, chapter_no=chapter_no)
    )


def make_references(conn, edition="BOOK-T1", base=2.5, count=5, length=18):
    codes = []
    for track in range(count):
        code = f"REF-{edition}-{track:02d}"
        series = [
            round(base + ((i * 3 + track * 7) % 13 - 6) * 0.02 + ((i * track) % 5 - 2) * 0.015, 4)
            for i in range(length)
        ]
        reference_takes.add(
            conn, reference_takes.ReferenceInput(code=code, edition=edition, rate_words_sec=series)
        )
        codes.append(code)
    return codes


def make_windows(conn, chapter, word_counts, length_ms=5000, source_ref="PCM-MASTER"):
    rows = []
    for index, words in enumerate(word_counts):
        start = index * length_ms
        data = original_windows.WindowInput(
            source_ref=source_ref,
            source_sha256=digest(source_ref),
            source_from_ms=start,
            source_to_ms=start + length_ms,
            word_count=words,
        )
        rows.append(original_windows.add(conn, chapter, data))
    return rows


def screen(conn, chapter_code):
    chapter_review.queue(conn, cat.chapter(conn, chapter_code, lock=True, phase="draft"))
    job = conn.execute("SELECT * FROM jobs WHERE kind='screen_audio_timing' ORDER BY id DESC LIMIT 1").fetchone()
    chapter_review.execute(conn, job["payload"]["code"])
    return chapter_review.evidence(conn, chapter_code)


def make_edit(conn, chapter, seq, rendered_ms, code=None, clip=None):
    chapter_code = chapter["code"] if isinstance(chapter, dict) else chapter
    code = code or f"EDIT-{chapter_code}-{seq}"
    clip = clip or f"CLIP-{chapter_code}-{seq}"
    data = patch_proposal.EditInput(
        code=code,
        seq=seq,
        proposed_clip=clip,
        proposed_sha256=digest(clip),
        rendered_ms=rendered_ms,
    )
    return patch_proposal.add(conn, chapter, data)


def insert_edit_direct(conn, chapter_code, seq, rendered_ms, code, clip):
    """Bypass the single-window proposal gate to seed an out-of-band artifact."""
    return conn.execute(
        "INSERT INTO synthetic_edits(code,chapter,seq,proposed_clip,proposed_sha256,rendered_ms) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
        (code, chapter_code, seq, clip, digest(clip), rendered_ms),
    ).fetchone()


def make_retention(conn, edit, actor="operator"):
    source = patch_proposal.source(conn, edit["chapter"], edit["seq"])
    data = retention_vault.RetentionInput(
        vault_slip=f"VAULT-{edit['code']}",
        source_ref=source["source_ref"],
        source_sha256=source["source_sha256"],
        from_ms=source["source_from_ms"],
        to_ms=source["source_to_ms"],
    )
    return retention_vault.record(conn, edit, data, actor)


def make_grant(conn, edit, ref=None, receipt=None, actor="admin"):
    ref = ref or f"GRANT-{edit['code']}"
    receipt = receipt or f"RECEIPT-{edit['code']}"
    return synthetic_license.grant(
        conn,
        edit["code"],
        synthetic_license.GrantInput(
            ref=ref, rights_receipt=receipt, allows_synthetic_timing=True
        ),
        actor,
    )


def full_edit_stack(conn, chapter, seq, rendered_ms, grant_ref=None):
    edit = make_edit(conn, chapter, seq, rendered_ms)
    make_retention(conn, edit)
    make_grant(conn, edit, ref=grant_ref)
    return edit
