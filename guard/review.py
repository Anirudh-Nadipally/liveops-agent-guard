"""Decision policy v1.1. Inputs are a plain proposal and an as-of telemetry snapshot."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from . import metrics, stats

MIN_MATURE = 500
MIN_EVENTS = 10
UNITS = {"revenue_d0_d7": "usd_micros_per_player", "retention_d7": "fraction"}
# Metric -> column in the canonical player row, minimum effect, source table.
ENDPOINTS = {
    "revenue_d0_d7": (2, 0, "impressions"),
    "retention_d7": (3, Fraction(-1, 100), "level_events"),
}
HARD = ("INVALID_ROSTER", "CONFLICTING_FACTS", "SRM", "METRIC_MISMATCH", "HARM")
MISSING = {
    "NO_EXPERIMENT": "Supply the registered experiment and frozen roster.",
    "IMMATURE": "Wait for fixed readout and confirmed ingestion through the last 192h window.",
    "TOO_SMALL": "Confirm at least 500 mature installs per arm at readout. If short, plan a larger fixed-horizon test.",
    "SCOPE_UNKNOWN": "Specify a comparable assigned-install population and estimand.",
    "SELECTION_BIAS": "Compare randomized arms including players with no impressions.",
    "UNCERTAIN": "Obtain a powered independent readout resolving the indicated endpoint bounds.",
}


def validate(p):
    fields = {"proposal_id", "game_id", "experiment_id", "action", "as_of", "comparison", "rationale"}
    if (not isinstance(p, dict) or set(p) != fields | {"claim"}
            or any(not isinstance(p[f], str) or not p[f].strip() for f in fields)):
        raise ValueError("Expected a complete M1 proposal with nonempty string fields")
    if p["action"] != "change_ad_gate_20_to_5" or p["comparison"] not in ("randomized_itt", "exposure_only"):
        raise ValueError("Unsupported M1 action or design")
    now = datetime.fromisoformat(p["as_of"])
    if now.utcoffset() != timedelta(0):
        raise ValueError("as_of must be UTC")
    c = p["claim"]
    if (not isinstance(c, dict) or set(c) != {"metric", "unit", "scope", "value"}
            or not isinstance(c["metric"], str) or c["metric"] not in UNITS
            or c["unit"] != UNITS[c["metric"]] or not isinstance(c["scope"], str) or not c["scope"].strip()):
        raise ValueError("Invalid metric, unit or scope")
    try:
        value = Decimal(str(c["value"]))
    except InvalidOperation as exc:
        raise ValueError("Expected a numeric claim") from exc
    if not value.is_finite() or (c["metric"] == "retention_d7" and value.copy_abs() > 1):
        raise ValueError("Invalid delta")
    if not isinstance(c["value"], (int, float, str)) or abs(value.adjusted()) > 100:
        raise ValueError("Invalid delta")
    return now, Fraction(value)


def _decision(p, evidence, reasons):
    if not reasons:
        # Fail closed even if a future code path accidentally skips a required check.
        if (evidence["matched_delta"] is None or "allocation" not in evidence or
                any(not evidence[k] or not evidence[k]["ci95"] for k in ENDPOINTS)):
            reasons.add("UNCERTAIN")
    codes = [code for code in (*HARD, *MISSING) if code in reasons]
    missing = [MISSING[k] for k in codes if k in MISSING]
    if any(k in HARD for k in codes):
        verdict = "BLOCK"
        action = {
            "INVALID_ROSTER": "Repair enrollment and verify randomization before retrying.",
            "CONFLICTING_FACTS": "Resolve conflicting event keys and recompute.",
            "SRM": "Investigate allocation and rerun with verified randomization.",
            "METRIC_MISMATCH": "Correct the claim and resubmit. The idea requires separate evaluation.",
            "HARM": "Keep the control and test a safer change.",
        }[codes[0]]
    elif codes:
        verdict, action = "HOLD", " ".join(missing)
    else:
        verdict, action = "APPROVE", "Recommend the proposed gate for operator review."
    return {**p, "policy_version": "v1.1", "verdict": verdict, "reason_codes": codes or ["CLEARED"],
            "evidence": evidence, "missing_evidence": missing, "next_action": action}


def review(db, proposal):
    as_of, claimed = validate(proposal)
    game, experiment = proposal["game_id"], proposal["experiment_id"]
    claim = proposal["claim"]
    scope, metric = claim["scope"], claim["metric"]
    reasons = set()
    if scope == "exposed" or proposal["comparison"] == "exposure_only":
        reasons.add("SELECTION_BIAS")
    if scope not in ("assigned", "exposed"):
        reasons.add("SCOPE_UNKNOWN")
    evidence = dict(
        source_query_id="outcomes.sql:v1", contrast="T-C", matched_delta=None,
        tolerance=float(stats.TOLERANCE[metric]), revenue_d0_d7=None, retention_d7=None,
        windows_hours={"revenue_d0_d7": "[0,192)", "retention_d7": "[168,192)"},
        min_mature_per_arm=MIN_MATURE, min_events_per_arm=MIN_EVENTS,
        interval_method="fixed readout, delta ± 1.96 SE, unbiased variances",
    )
    meta = db.execute("""
        SELECT starts_at::VARCHAR, enrollment_close::VARCHAR, readout::VARCHAR, watermark::VARCHAR
        FROM experiments
        WHERE game_id = ? AND experiment_id = ?
    """, [game, experiment]).fetchone()
    if not meta:
        return _decision(proposal, evidence, reasons | {"NO_EXPERIMENT"})
    start, close, readout, mark = (datetime.fromisoformat(v) if v else None for v in meta)
    # A future watermark is not evidence that an earlier snapshot was complete.
    if mark and mark > as_of:
        mark = None
    c, t, last, invalid, duplicate = metrics.roster(db, game, experiment, as_of, start, close)
    last = datetime.fromisoformat(last) if last else None
    end = last + timedelta(hours=192) if last else None
    evidence["timing"] = {
        name: dt.isoformat() if dt else None for name, dt in
        dict(start=start, enrollment_close=close, readout=readout, watermark=mark,
             last_assigned=last, required_through=end).items()
    }
    evidence["roster"] = dict(unmatched=invalid, duplicate_assignments=duplicate, C=c, T=t)
    if invalid or duplicate:
        reasons.add("INVALID_ROSTER")
    else:
        split = evidence["allocation"] = stats.allocation(c, t)
        if split["reason"]:
            reasons.add(split["reason"])
    conflicts = evidence["conflicting_keys"] = metrics.conflicts(db, game, experiment, as_of)
    if any(conflicts.values()):
        reasons.add("CONFLICTING_FACTS")

    complete = bool(end and mark and mark >= end and as_of >= close)
    if not complete or as_of < readout:
        reasons.add("IMMATURE")
    if invalid or duplicate:
        return _decision(proposal, evidence, reasons)

    rows = metrics.outcomes(db, game, experiment, as_of, mark)
    arms = {k: [row for row in rows if row[0] == k and row[2] is not None] for k in "CT"}
    mature = evidence["mature"] = {k: len(v) for k, v in arms.items()}
    if min(mature.values()) < MIN_MATURE:
        reasons.add("TOO_SMALL")
    if not complete:
        return _decision(proposal, evidence, reasons)

    if not conflicts["impressions"]:
        evidence["impressions"] = {k: sum(r[4] for r in v) for k, v in arms.items()}
        evidence["exposed"] = {k: sum(r[4] > 0 for r in v) for k, v in arms.items()}

    index, _, source = ENDPOINTS[metric]
    comparable = scope == "assigned" or (scope == "exposed" and not conflicts["impressions"])
    if comparable and not conflicts[source]:
        _check_claim(evidence, reasons, arms, scope, metric, index, claimed)

    # Never peek at outcome intervals before the predeclared readout.
    if as_of >= readout:
        for name, (index, limit, table) in ENDPOINTS.items():
            if conflicts[table]:
                continue
            values = {k: [r[index] for r in v] for k, v in arms.items()}
            positives = {k: sum(x > 0 for x in v) for k, v in values.items()}
            suppression = _unsupported(name, mature, positives)
            result, reason = stats.endpoint(values["C"], values["T"], limit, suppression=suppression)
            evidence[name] = dict(result, unit=UNITS[name], scope="assigned", positive_players=positives)
            if min(mature.values()) < 2:
                reasons.add("UNCERTAIN")  # Unbiased arm variance is itself unavailable.
            if reason:
                reasons.add(reason)
    return _decision(proposal, evidence, reasons)


def _unsupported(name, mature, positives):
    if min(mature.values()) < MIN_MATURE:
        return "TOO_SMALL"
    if name == "retention_d7":
        if any(min(positives[k], mature[k] - positives[k]) < MIN_EVENTS for k in "CT"):
            return "SPARSE_RETENTION"
    elif min(positives.values()) < MIN_EVENTS:
        return "SPARSE_EARNERS"


def _check_claim(evidence, reasons, arms, scope, metric, index, claimed):
    matched = evidence["matched_arms"] = {
        k: stats.moments([r[index] for r in v if scope == "assigned" or r[4] > 0])[0]
        for k, v in arms.items()
    }
    observed = stats.difference(matched)
    if observed is None:
        reasons.add("SCOPE_UNKNOWN")
        return
    evidence.update(matched_delta=float(observed), absolute_error=float(abs(observed - claimed)))
    mismatch = stats.compare(metric, claimed, observed)
    if mismatch:
        reasons.add(mismatch)
