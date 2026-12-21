"""M2 policy constants are synthetic. Proposals carry observations, never permissions."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from guard import metrics

CAP = 1_500_000_000
HURDLE = 1
MIN_MARKETS = 30
WEIGHTS = {"US": Fraction(1, 2), "IN": Fraction(1, 2)}
DELIVERY = {"request": Fraction(8, 10), "fill": Fraction(7, 10), "render": Fraction(8, 10)}
MIN_UPSTREAM = 100
MIN_ATTEMPTS, MIN_ERRORS = 100, 20
COVERAGE, NEAR = Fraction(9, 10), Fraction(1, 100)
BOUNDS = {"completion_24h": 0, "retention_d7": Fraction(-1, 100), "revenue_d0_d7": -1000}


def schema(db):
    metrics.schema(db)
    db.execute(Path(__file__).with_name("schema.sql").read_text())


def ratio(num, den):
    return num / den if den and num is not None else None


def study(db, game, key, now):
    row = db.execute("""
        SELECT design, starts_at::VARCHAR, enrollment_close::VARCHAR, readout::VARCHAR,
               watermark::VARCHAR, markets, base_micros, test_micros
        FROM studies WHERE game_id=? AND study_id=?
    """, [game, key]).fetchone()
    if not row:
        return None
    start, close, readout, mark = (datetime.fromisoformat(v) if v else None for v in row[1:5])
    if mark and mark > now:
        mark = None
    end = close + timedelta(hours=192)
    return dict(design=row[0], start=start.isoformat(), close=close.isoformat(),
                readout=readout.isoformat(), watermark=mark.isoformat() if mark else None,
                required_through=end.isoformat(), complete=bool(now >= readout and mark and mark >= end),
                markets=row[5], base_micros=row[6], test_micros=row[7])


# Only registered actions and claims can reach the corresponding raw queries.
CLAIMS = {
    "ipm": ("creative", "installs_per_1000_paid"),
    "roas": ("creative", "revenue_per_spend"),
    "revenue_per_install": ("assigned", "usd_micros_per_player"),
    "fill_rate": ("requests", "fraction"),
    "error_rate": ("dense_attempts", "fraction"),
    "completion_delta": ("assigned_T-C", "fraction"),
}
ACTIONS = {
    "scale_creative": ("ipm", "roas"),
    "raise_difficulty": ("revenue_per_install",),
    "investigate_fill": ("fill_rate",),
    "replicate_board": ("error_rate",),
    "enable_forgiving_hitbox": ("completion_delta",),
}
HARD = {
    "CAP_EXCEEDED": "Reduce the proposed daily total to the cap or below before resubmission.",
    "INVALID_ACQUISITION": "Repair duplicated or contradictory acquisition records and reconcile installs.",
    "BILLING_MISMATCH": "Reconcile invoice and media spend by creative and network.",
    "INVALID_ROSTER": "Rebuild the eligible roster and verify one assignment per unit.",
    "CONFLICTING_FACTS": "Resolve duplicate or inconsistent event keys.",
    "SRM": "Investigate assignment imbalance before a new randomized test.",
    "METRIC_MISMATCH": "Correct the reported calculation and resubmit on the same evidence.",
    "HARM": "Keep the control. Test a smaller or safer intervention.",
}
HOLD = {
    "NO_STUDY": "Supply the registered study and outcome window.",
    "IMMATURE": "Wait for fixed readout and ingestion through the last day-seven window.",
    "NO_SPEND_DATA": "Supply media delivery rows for the proposed creative.",
    "MISSING_ATTRIBUTION": "Reconcile every attributed install to its unique paid cohort.",
    "MISSING_MONEY": "Obtain complete media invoices and observed impression revenue.",
    "ZERO_SPEND": "Provide a paid cohort with measurable acquisition cost.",
    "ZERO_INSTALLS": "Collect attributable installs before claiming install quality.",
    "BELOW_HURDLE": "Improve onboarding and recover media costs before testing more spend.",
    "MIX_SHIFT": "Compare creatives at a fixed geo allocation in a stratified test.",
    "NO_INCREMENTAL_TEST": "Randomize a capped budget increment across isolated markets.",
    "UNTESTED_BUDGET": "Limit the request to the tested total on the same markets for one day.",
    "DESIGN_MISMATCH": "Match the proposed comparison to the registered design.",
    "TOO_SMALL": "Collect the required independent units in a new fixed-horizon test.",
    "UNCERTAIN": "Obtain adequate event support and decisive fixed-readout bounds.",
    "MISSING_CONNECTIVITY": "Recover per-session connectivity and verify online eligibility.",
    "MISSING_DELIVERY": "Reconcile candidate slots, requests, fills and render receipts.",
    "NO_FILL_SIGNAL": "Check online request volume and delivery by stage before diagnosing fill.",
    "UNSUPPORTED_DIFFICULTY": "Keep difficulty unchanged. Test difficulty separately with retention guardrails.",
    "SPATIAL_GAPS": "Collect device width and target distance for enough failed attempts.",
    "AMBIGUOUS_FRICTION": "Randomize hitbox forgiveness on an unchanged dense board before copying it.",
    "MISSING_EVIDENCE": "Supply complete comparable observations for the claimed scope.",
}
APPROVAL = {
    "scale_creative": "Run only the tested total for one day across the registered markets, then reassess.",
    "enable_forgiving_hitbox": "Enable only the tested forgiving hitbox on this board.",
    "investigate_fill": "Inspect no-fill responses and inventory by network. No production change authorized.",
}


def review(db, p):
    if not isinstance(p, dict):
        raise ValueError("Expected an M2 proposal")
    fields = {"proposal_id", "game_id", "study_id", "action", "comparison", "as_of", "rationale"}
    extra = {"daily_budget_micros", "creative_id", "reference_id"} if p.get("action") == "scale_creative" else set()
    if set(p) != fields | extra | {"claim"} or any(not isinstance(p[k], str) or not p[k].strip() for k in fields):
        raise ValueError("Invalid M2 proposal")
    if extra and (type(p["daily_budget_micros"]) is not int or p["daily_budget_micros"] <= 0
                  or not isinstance(p["creative_id"], str) or not p["creative_id"]
                  or (p["reference_id"] is not None and not isinstance(p["reference_id"], str))):
        raise ValueError("Specify a creative and a positive daily budget in integer micros")
    now = datetime.fromisoformat(p["as_of"])
    claim = p["claim"]
    if (now.utcoffset() != timedelta(0) or not isinstance(claim, dict)
            or set(claim) != {"metric", "value", "unit", "scope"}
            or claim["metric"] not in ACTIONS.get(p["action"], ())
            or (claim["scope"], claim["unit"]) != CLAIMS[claim["metric"]]):
        raise ValueError("Unsupported UTC time, action or claim")
    try:
        decimal = Decimal(str(claim["value"]))
    except InvalidOperation as exc:
        raise ValueError("Expected a decimal claim") from exc
    minimum = -1 if claim["metric"] == "completion_delta" else 0
    if (not decimal.is_finite() or abs(decimal.adjusted()) > 100 or decimal < minimum
            or (claim["unit"] == "fraction" and decimal > 1)
            or (claim["metric"] == "ipm" and decimal > 1000)):
        raise ValueError("Claim outside the metric domain")
    value = Fraction(decimal)
    if extra:
        from .acquisition import assess
    else:
        from .ring import assess
    e, reasons, observed, limitation = assess(db, p, now)
    e["matched_value"] = float(observed) if observed is not None else None
    tolerance = 1 if claim["metric"] == "revenue_per_install" else Fraction(1, 10000)
    e["tolerance"] = float(tolerance)
    if observed is not None and abs(observed - value) > tolerance:
        reasons.add("METRIC_MISMATCH")
    if observed is None and not reasons:
        reasons.add("MISSING_EVIDENCE")
    if not reasons and p["action"] not in APPROVAL:
        reasons.add("DESIGN_MISMATCH")
    codes = [k for k in (*HARD, *HOLD) if k in reasons]
    if set(codes) != reasons:
        raise ValueError("Unregistered decision reason")
    verdict = "BLOCK" if reasons.intersection(HARD) else "HOLD" if codes else "APPROVE"
    missing = [HOLD[k] for k in codes if k in HOLD]
    permission = "none"
    if verdict == "APPROVE":
        permission = {"investigate_fill": "investigation_only", "scale_creative": "one_tested_day",
                      "enable_forgiving_hitbox": "tested_board_only"}[p["action"]]
    return dict(**p, policy_version="v2", verdict=verdict, reason_codes=codes or ["CLEARED"],
                evidence=e, missing_evidence=missing, limitations=limitation, permission=permission,
                next_action=" ".join((HARD | HOLD)[k] for k in codes) if codes else APPROVAL[p["action"]])
