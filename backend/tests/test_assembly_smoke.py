"""Smoke test: migrations, screening and assembly previews run on real Postgres."""
from tests import factories as f


def test_screening_and_assembly_smoke(users):
    conn = users
    f.make_edition(conn)
    chapter = f.make_chapter(conn)
    f.make_references(conn)
    # 12 words per 5s window => 2.4 wps, close to the calibrated ~2.5 band.
    f.make_windows(conn, chapter, [12] * 8)
    evidence = f.screen(conn, chapter["code"])
    assert len(evidence["findings"]) == 6
    assert all(not row["anomaly"] for row in evidence["findings"])

    from domain import chapter_assembly
    result = chapter_assembly.evaluate(conn, chapter["code"])
    assert result["status"] == "feasible"
    assert result["replacement_count"] == 0
    assert [decision["source"] for decision in result["decisions"]] == ["original"] * 8
