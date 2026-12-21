"""A deterministic restriction on the M2 permission. No I/O or provider imports."""
from copy import deepcopy
from dataclasses import asdict, dataclass

from .contract import MODEL, RUBRIC, valid


def route(item):
    if item["reliance"]:
        return "required", "The submission makes the action contingent on feedback."
    if item["inference"]:
        return "required", "The submission relies on a causal or scope interpretation."
    if item["feedback"] or item["base"]["evidence"].get("qualitative_question"):
        return "diagnostic", "Comments or an open investigation question can guide follow-up."
    return "none", "No qualitative dependency or diagnostic question."


@dataclass(frozen=True)
class Thresholds:
    clear_yes: float = .30
    overclaim_yes: float = .70
    claim_confidence: float = .65
    cause_confidence: float = .60
    score_confidence: float = .60
    material_score: float = 2.


FOLLOW_UP = {
    "input_friction": "Inspect tap offsets by device and test targeting on an unchanged board.",
    "logical_difficulty": "Test a hint with hitboxes held fixed and measure assigned-player completion.",
    "monetization_friction": "Trace redirects, completed views and reward grants before changing ad flow.",
    "mixed": "Separate targeting and puzzle explanations with independent hitbox and hint arms.",
    "other": "Ask for a reproduction of the reported issue in its original context.",
    "insufficient_evidence": "Sample task-specific feedback across devices and treatment arms.",
}


def concerns(item, answers, t):
    claim = answers["causal_overclaim"]
    if claim["confidence"] < t.claim_confidence:
        yield "LOW_CONFIDENCE"
    elif claim["p_yes"] >= t.overclaim_yes:
        yield "CAUSAL_OVERCLAIM"
    elif claim["p_yes"] > t.clear_yes:
        yield "UNCERTAIN_CLAIM"
    # Only a dependency on reports makes topic and ambiguity decision-critical.
    if item["reliance"]:
        cause, score = answers["frustration_cause"], answers["ambiguity_severity"]
        if cause["confidence"] < t.cause_confidence or score["confidence"] < t.score_confidence:
            yield "LOW_FEEDBACK_CONFIDENCE"
        # The only supported report dependency is target selection on a forgiving hitbox.
        if item["base"]["action"] != "enable_forgiving_hitbox" or cause["choice"] != "input_friction":
            yield "UNRESOLVED_FEEDBACK"
        if score["score"] >= t.material_score:
            yield "MATERIAL_AMBIGUITY"


def hybrid(item, review=None, thresholds=Thresholds()):
    b = item["base"]
    eligibility, why = route(item)
    codes = []
    verdict, next_action = b["verdict"], b["next_action"]
    if not isinstance(review, dict) or review.get("status") not in ("live", "replay", "test", "unavailable"):
        review = {"status": "unavailable", "error": "missing_review"}
    audit = {k: deepcopy(review[k]) for k in ("status", "error", "capture") if k in review}
    answers = None
    if eligibility == "none":
        audit = {"status": "skipped"}
    elif review.get("status") in ("live", "replay", "test"):
        if valid(review.get("answers")):
            answers = audit["answers"] = deepcopy(review["answers"])
        else:
            audit = dict(status="unavailable", error="invalid_response")
    if eligibility == "required":
        codes = list(concerns(item, answers, thresholds)) if answers else ["AI_UNAVAILABLE"]
        if verdict == "APPROVE" and codes:
            verdict = "HOLD"
            if item["reliance"]:
                next_action = "Run a targeted usability study comparing intended and selected pieces."
            elif b["action"] == "scale_creative":
                next_action = "Limit the claim to tested markets and D0–D7 or randomize spend in additional markets."
            else:
                next_action = "Limit the claim to 24h completion here or randomize the setting on additional boards."
            if not answers:
                next_action = "Complete the missing review before proceeding. " + next_action
    elif eligibility == "diagnostic" and not answers:
        codes.append("DIAGNOSTIC_UNAVAILABLE")
    if answers and eligibility == "diagnostic":
        c = answers["frustration_cause"]
        topic = c["choice"] if c["confidence"] >= thresholds.cause_confidence else "insufficient_evidence"
        next_action += " " + FOLLOW_UP[topic]
    approved = verdict == "APPROVE"
    return dict(original_verdict=b["verdict"], verdict=verdict, original_permission=b["permission"],
                permission=b["permission"] if approved else "none",
                active_daily_budget_micros=b.get("daily_budget_micros") if approved else None,
                eligibility=eligibility, routing_reason=why, review_codes=codes, next_action=next_action,
                model=MODEL, rubric=RUBRIC, policy="qualitative-v1", thresholds=asdict(thresholds), review=audit)
