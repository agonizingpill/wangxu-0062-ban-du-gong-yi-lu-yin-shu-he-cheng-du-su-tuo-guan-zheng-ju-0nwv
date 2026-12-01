"""Rule tests for whole-chapter assembly selection and chained re-judgment."""
import pytest

from core.errors import DomainError
from domain import chapter_assembly as assembly, chapter_review, synthetic_license
from tests import factories as f

NORMAL = 12
SPIKE = 30
FIXED_MS = 12000
WINDOW_MS = 5000


def _chapter(conn, word_counts, chapter="CHAPTER-T1"):
    f.make_edition(conn)
    row = f.make_chapter(conn, code=chapter)
    f.make_references(conn)
    f.make_windows(conn, row, word_counts)
    f.screen(conn, chapter)
    return row


def _anomalies(conn, chapter):
    evidence = chapter_review.evidence(conn, chapter)
    return [row["seq"] for row in evidence["findings"] if row["anomaly"]]


def test_first_two_windows_are_never_replaced(users):
    conn = users
    chapter = _chapter(conn, [NORMAL] * 8)
    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    first_two = result["decisions"][:2]
    assert all(decision["source"] == "original" for decision in first_two)
    assert all(decision["within_band"] is None for decision in first_two)
    assert all(decision["within_band"] for decision in result["decisions"][2:])


def test_edit_requires_retention_and_live_grant_to_be_candidate(users):
    conn = users
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    target = 4
    assert target in _anomalies(conn, chapter["code"])
    edit = f.make_edit(conn, chapter, target, rendered_ms=FIXED_MS)

    # Without retention and a live grant the edit is not a usable candidate.
    assert assembly.evaluate(conn, chapter["code"])["status"] == "deferred"

    f.make_retention(conn, edit)
    assert assembly.evaluate(conn, chapter["code"])["status"] == "deferred"

    grant = f.make_grant(conn, edit)
    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    chosen = next(d for d in result["decisions"] if d["seq"] == target)
    assert chosen["source"] == "synthetic"
    assert chosen["grant_ref"] == grant["ref"]
    assert chosen["vault_slip"] == f"VAULT-{edit['code']}"

    # Withdrawing the only live grant removes the candidate again.
    synthetic_license.revoke(conn, edit["code"], grant["ref"], "admin")
    assert assembly.evaluate(conn, chapter["code"])["status"] == "deferred"


def test_repairing_root_anomaly_clears_the_propagated_chain(users):
    conn = users
    # The seq 4 spike also pushes seq 6 out of band through the AR(2) lags.
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    assert set(_anomalies(conn, chapter["code"])) == {4, 6}
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)

    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    # One replacement at the root is enough once assembled rates are re-judged.
    assert result["replacement_count"] == 1
    replaced = {d["seq"] for d in result["decisions"] if d["source"] == "synthetic"}
    assert replaced == {4}
    assert all(d["within_band"] for d in result["decisions"][2:])


def test_minimum_replacement_assembly_is_chosen(users):
    conn = users
    # Two well-separated spikes each propagate one extra anomaly, so the chapter
    # only passes when both roots (seq 4 and seq 8) are repaired.
    chapter = _chapter(
        conn,
        [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL],
    )
    assert set(_anomalies(conn, chapter["code"])) == {4, 6, 8, 10}
    evidence = {row["seq"]: row for row in chapter_review.evidence(conn, chapter["code"])["findings"]}

    def in_band_duration(seq):
        words = conn.execute(
            "SELECT word_count FROM reading_windows WHERE chapter=%s AND seq=%s",
            (chapter["code"], seq),
        ).fetchone()["word_count"]
        return int(words * 1000 / evidence[seq]["expected_wps"])

    f.full_edit_stack(conn, chapter, 4, rendered_ms=in_band_duration(4))
    f.full_edit_stack(conn, chapter, 8, rendered_ms=in_band_duration(8))

    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    assert result["replacement_count"] == 2
    assert {d["seq"] for d in result["decisions"] if d["source"] == "synthetic"} == {4, 8}
    assert all(d["within_band"] for d in result["decisions"][2:])


def test_infeasible_when_no_passing_assembly(users):
    conn = users
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    # Seed an edit that keeps the fast 6 wps rate, bypassing the proposal gate
    # because the gate itself would reject an out-of-band artifact.
    edit = f.insert_edit_direct(conn, chapter["code"], 4, WINDOW_MS, "EDIT-FAST", "CLIP-FAST")
    f.make_retention(conn, edit)
    f.make_grant(conn, edit)
    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "deferred"
    assert "No assembly" in result["reason"]


def test_tied_minimal_assemblies_defer(users):
    conn = users
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    edit_a = f.make_edit(conn, chapter, 4, rendered_ms=FIXED_MS, code="EDIT-A", clip="CLIP-A")
    edit_b = f.make_edit(conn, chapter, 4, rendered_ms=FIXED_MS, code="EDIT-B", clip="CLIP-B")
    for edit in (edit_a, edit_b):
        f.make_retention(conn, edit)
        f.make_grant(conn, edit)
    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "deferred"
    assert result["replacement_count"] == 1
    assert result["tie_count"] == 2
    assert "several minimum-replacement" in result["reason"].lower()


def test_multiple_live_grants_on_one_edit_do_not_create_a_tie(users):
    conn = users
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    edit = f.make_edit(conn, chapter, 4, rendered_ms=FIXED_MS)
    f.make_retention(conn, edit)
    first = f.make_grant(conn, edit, ref="GRANT-FIRST", receipt="RECEIPT-1")
    f.make_grant(conn, edit, ref="GRANT-SECOND", receipt="RECEIPT-2")
    result = assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    assert result["replacement_count"] == 1
    chosen = next(d for d in result["decisions"] if d["seq"] == 4)
    assert chosen["grant_ref"] == first["ref"]


def test_assembled_rates_are_judged_with_a_chained_model(users):
    conn = users
    chapter = _chapter(conn, [NORMAL, NORMAL, NORMAL, SPIKE, NORMAL, NORMAL, NORMAL, NORMAL])
    f.full_edit_stack(conn, chapter, 4, rendered_ms=FIXED_MS)

    seen = []

    class StubModel:
        def predict(self, pairs):
            seen.append(list(pairs[0]))
            return [2.5]

    original = assembly._load_calibration
    assembly._load_calibration = lambda _conn, _chapter: (StubModel(), 0.6, "d" * 64)
    try:
        result = assembly.evaluate(conn, chapter["code"])
    finally:
        assembly._load_calibration = original

    assert result["status"] == "feasible"
    rates = [d["rate_wps"] for d in result["decisions"]]
    assert rates[3] == 2.5  # window 4 was repaired
    # Every judged window is fed exactly two prior assembled rates.
    assert all(len(pair) == 2 for pair in seen)
    # The repaired rate must enter later judgments as an AR lag, proving the
    # re-judgment runs on assembled (post-patch) rates rather than the master.
    downstream = seen[2:]  # judgments for window 5 and beyond
    assert any(pair == [rates[2], rates[3]] for pair in downstream)  # window 5 lags
    assert any(pair == [rates[3], rates[4]] for pair in downstream)  # window 6 lags


def test_stale_calibration_digest_is_rejected(users):
    conn = users
    chapter = _chapter(conn, [NORMAL] * 8)
    conn.execute(
        "UPDATE chapter_rate_reviews SET training_digest=%s WHERE chapter=%s",
        ("a" * 64, chapter["code"]),
    )
    with pytest.raises(DomainError) as exc:
        assembly.evaluate(conn, chapter["code"])
    assert exc.value.status == 409
    assert "calibration" in exc.value.detail.lower()
