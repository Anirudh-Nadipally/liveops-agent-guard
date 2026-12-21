"""Pair preassigned snapshots with new narratives. The provider receives only request data."""
import json
from pathlib import Path

from guard.qualitative.capture import Session
from guard.qualitative.contract import digest
from guard.qualitative.policy import hybrid, route
from .numerical import arms
from .submissions import materialize, payload, submissions

STORE = Path("captures/heldout")
LABELS = Path("evaluation/candidate_labels.json")


def prepare(rows):
    cases = {}
    labels = json.loads(LABELS.read_text())
    seeds = sorted({r["seed"] for r in rows})
    for i,s in enumerate(submissions(),1):
        key = f"q{i:02}"
        source, = (r for r in rows if r["scenario"] == s["source"] and r["seed"] == seeds[s["slot"]])
        # Frozen M3 attaches narratives after numerical verification. All quantitative
        # fields and the requested action are shared, including across pair members.
        item = materialize(source["deterministic"],s)
        req = payload(item)
        eligibility, why = route(item)
        ref = source["reference"]["acceptable"]
        candidate = labels[key]
        acceptable = candidate["acceptable_if_quantitatively_clear"] if ref == ["APPROVE"] else ref
        cases[key] = dict(id=key, source=source["id"], pair=(i+1)//2, family=source["family"],
                          seed=source["seed"], action=source["action"], request=req, input_digest=digest(req),
                          eligibility=eligibility, routing=why, item=item, candidate=candidate,
                          reference=dict(acceptable=acceptable, numerical=ref))
    if cases.keys() != labels.keys() or len({x["input_digest"] for x in cases.values()}) != len(cases):
        raise ValueError("Candidate set or input identities are inconsistent")
    return cases


def review_manifest(cases):
    return [{k:v for k,v in c.items() if k not in ("item","request")} | {"input":c["request"]["input"]}
            for c in cases.values()]


def replay(cases, directory=STORE):
    session = Session("replay", directory)
    rows = []
    for case in cases.values():
        item = case["item"]
        b = item["base"]
        results = arms(b,b,case["eligibility"]=="required")
        results["D"] = None
        review = session.get(case["request"])
        decision = None
        if review["status"] == "replay":
            decision = hybrid(item,review)
            results["D"] = dict(verdict=decision["verdict"], permission=decision["permission"],
                                daily_micros=decision["active_daily_budget_micros"])
        row = {k:v for k,v in case.items() if k not in ("item","request")}
        rows.append(dict(row, arms=results, review=review, original_reasons=b["reason_codes"],
                         hybrid={k:v for k,v in decision.items() if k!="review"} if decision else None))
    return rows
