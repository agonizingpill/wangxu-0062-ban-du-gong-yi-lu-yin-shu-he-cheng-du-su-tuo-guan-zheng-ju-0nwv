"""Whole-chapter assembly: choose original spans or licensed timing edits.

A chapter passes when every judged window (the first two windows only feed the
AR(2) lags) stays within the calibrated band once the assembled reading rates,
including replaced windows, are re-judged window by window with the same
reference calibration. Among every passing assembly we keep the one replacing
the fewest windows; when no assembly passes or several minimal assemblies tie
the chapter is deferred instead of picking arbitrarily.
"""
from hashlib import sha256
import json

from core.errors import DomainError
from domain import reference_takes, robust_ar

RATE_SCALE = 1000.0
# Two distinct optimal traces are enough to prove that the optimum is not unique.
TRACE_CAP = 2


def _rate(word_count, duration_ms):
    return word_count * RATE_SCALE / duration_ms


def _round_rate(value):
    return round(value, 9)


def _load_calibration(conn, chapter):
    review = conn.execute(
        "SELECT * FROM chapter_rate_reviews WHERE chapter=%s FOR SHARE", (chapter,)
    ).fetchone()
    if review is None:
        raise DomainError(409, "Run the same-edition timing screening before assembling the chapter")
    refs = reference_takes.observations(
        conn,
        conn.execute("SELECT edition FROM source_chapters WHERE code=%s", (chapter,)).fetchone()[
            "edition"
        ],
    )
    model, _limit, _rows, digest = robust_ar.fit(refs)
    if digest != review["training_digest"]:
        raise DomainError(409, "Reference calibration changed since screening; re-screen before assembling")
    return model, review["threshold"], digest


def _load_windows(conn, chapter):
    windows = conn.execute(
        "SELECT chapter,seq,source_ref,source_sha256,source_from_ms,source_to_ms,word_count "
        "FROM reading_windows WHERE chapter=%s ORDER BY seq", (chapter,)
    ).fetchall()
    if len(windows) < 3:
        raise DomainError(409, "At least three audited windows are required for an assembly")
    return windows


def _load_candidates(conn, chapter):
    """Return eligible synthetic choices per window seq.

    An edit is eligible only when its original span is retained and it still
    holds a live grant bound to this edit. Grants are locked so a concurrent
    withdrawal is resolved before selection rather than inside a stale plan.
    """
    rows = conn.execute(
        "WITH chosen AS ("
        "  SELECT DISTINCT ON (e.code) e.code AS edit_code, g.ref AS grant_ref "
        "  FROM synthetic_edits e "
        "  JOIN original_retention v ON v.edit=e.code "
        "  JOIN synthetic_grants g ON g.edit=e.code AND g.revoked_by IS NULL "
        "  WHERE e.chapter=%s ORDER BY e.code,g.ref"
        ") "
        "SELECT e.*, v.vault_slip, c.grant_ref FROM chosen c "
        "JOIN synthetic_edits e ON e.code=c.edit_code "
        "JOIN original_retention v ON v.edit=e.code "
        "JOIN synthetic_grants g ON g.edit=e.code AND g.ref=c.grant_ref "
        "ORDER BY e.seq,e.code FOR UPDATE OF g",
        (chapter,),
    ).fetchall()
    candidates = {}
    for row in rows:
        choice = {
            "kind": "synthetic",
            "edit": row["code"],
            "seq": row["seq"],
            "clip": row["proposed_clip"],
            "clip_sha256": row["proposed_sha256"],
            "rendered_ms": row["rendered_ms"],
            "vault_slip": row["vault_slip"],
            "grant_ref": row["grant_ref"],
        }
        candidates.setdefault(row["seq"], []).append(choice)
    return candidates


def _original_choice(window):
    return {
        "kind": "original",
        "seq": window["seq"],
        "clip": window["source_ref"],
        "clip_sha256": window["source_sha256"],
        "rendered_ms": window["source_to_ms"] - window["source_from_ms"],
        "vault_slip": None,
        "grant_ref": None,
    }


def _choice_rate(choice, window):
    return _round_rate(_rate(window["word_count"], choice["rendered_ms"]))


def _within_band(model, threshold, lags, current_rate):
    predicted = float(model.predict([list(lags)])[0])
    residual = current_rate - predicted
    return abs(residual) <= threshold, round(predicted, 6), round(residual, 6)


def evaluate(conn, chapter):
    """Compute the unique minimum-replacement passing assembly, or defer."""
    model, threshold, digest = _load_calibration(conn, chapter)
    windows = _load_windows(conn, chapter)
    candidates = _load_candidates(conn, chapter)

    choices_by_seq = {}
    rates_by_seq = {}
    for window in windows:
        seq = window["seq"]
        options = [_original_choice(window)]
        if seq > 2:
            options.extend(candidates.get(seq, ()))
        choices_by_seq[seq] = options
        rates_by_seq[seq] = [_choice_rate(option, window) for option in options]

    # DP state: (rate at seq-1, rate at seq) -> best cost and up to TRACE_CAP
    # distinct full choice traces. Costs count replaced windows.
    states = {}
    first_seq, second_seq = 1, 2
    for c0, r0 in zip(choices_by_seq[first_seq], rates_by_seq[first_seq]):
        if c0["kind"] != "original":
            continue
        for c1, r1 in zip(choices_by_seq[second_seq], rates_by_seq[second_seq]):
            if c1["kind"] != "original":
                continue
            key = (r0, r1)
            trace = (c0, c1)
            states.setdefault(key, {"cost": 0, "traces": []})
            if len(states[key]["traces"]) < TRACE_CAP:
                states[key]["traces"].append(trace)

    for window in windows[2:]:
        seq = window["seq"]
        next_states = {}
        for (prev_rate, last_rate), node in states.items():
            for choice, rate in zip(choices_by_seq[seq], rates_by_seq[seq]):
                ok, _predicted, _residual = _within_band(model, threshold, (prev_rate, last_rate), rate)
                if not ok:
                    continue
                cost = node["cost"] + (1 if choice["kind"] == "synthetic" else 0)
                key = (last_rate, rate)
                target = next_states.get(key)
                if target is None or cost < target["cost"]:
                    next_states[key] = {
                        "cost": cost,
                        "traces": [trace + (choice,) for trace in node["traces"][:TRACE_CAP]],
                    }
                elif cost == target["cost"]:
                    existing = {tuple((step["kind"], step.get("edit")) for step in trace)
                                for trace in target["traces"]}
                    for trace in node["traces"]:
                        extended = trace + (choice,)
                        signature = tuple((step["kind"], step.get("edit")) for step in extended)
                        if signature not in existing and len(target["traces"]) < TRACE_CAP:
                            target["traces"].append(extended)
                            existing.add(signature)
        states = next_states
        if not states:
            return {"status": "deferred", "reason": "No assembly keeps every judged window within the calibrated band",
                    "training_digest": digest, "threshold": threshold}

    minimum = min(node["cost"] for node in states.values())
    optimal_traces = []
    for node in states.values():
        if node["cost"] == minimum:
            optimal_traces.extend(node["traces"])
    signatures = {tuple((step["kind"], step.get("edit")) for step in trace) for trace in optimal_traces}
    if len(signatures) > 1:
        return {"status": "deferred",
                "reason": "Several minimum-replacement assemblies pass; chapter is deferred pending a decision",
                "training_digest": digest, "threshold": threshold,
                "replacement_count": minimum, "tie_count": len(signatures)}

    trace = optimal_traces[0]
    assembled_rates = [
        _choice_rate(trace[index], windows[index]) for index in range(len(windows))
    ]
    decisions = []
    for index, window in enumerate(windows):
        seq = window["seq"]
        choice = trace[index]
        decision = {
            "seq": seq,
            "source": choice["kind"],
            "clip": choice["clip"],
            "clip_sha256": choice["clip_sha256"],
            "rendered_ms": choice["rendered_ms"],
            "rate_wps": assembled_rates[index],
            "edit": choice.get("edit"),
            "grant_ref": choice.get("grant_ref"),
            "vault_slip": choice.get("vault_slip"),
        }
        if seq >= 3:
            ok, predicted, residual = _within_band(
                model, threshold, assembled_rates[index - 2:index], assembled_rates[index]
            )
            decision.update({"predicted_wps": predicted, "residual_wps": residual, "within_band": ok})
        else:
            decision.update({"predicted_wps": None, "residual_wps": None, "within_band": None})
        decisions.append(decision)

    return {
        "status": "feasible",
        "training_digest": digest,
        "threshold": threshold,
        "replacement_count": minimum,
        "decisions": decisions,
    }


def manifest_body(chapter, evaluation):
    return {
        "chapter": chapter,
        "training_digest": evaluation["training_digest"],
        "threshold": evaluation["threshold"],
        "replacement_count": evaluation["replacement_count"],
        "decisions": [
            {key: decision[key] for key in (
                "seq", "source", "clip", "clip_sha256", "rendered_ms", "rate_wps",
                "edit", "grant_ref", "vault_slip", "predicted_wps", "residual_wps", "within_band",
            )}
            for decision in evaluation["decisions"]
        ],
    }


def digest_of(body):
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
