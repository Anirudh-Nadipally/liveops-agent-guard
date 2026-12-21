"""Synthetic M3 development cases on seed-42 M2 evidence. Live capture requires explicit opt-in."""
import argparse
import json
from pathlib import Path

from guard.domain import demo
from guard.qualitative.capture import Session
from guard.qualitative.contract import MODEL, QUESTIONS, RUBRIC, digest, request
from guard.qualitative.development import examples
from guard.qualitative.policy import hybrid, route


def evaluate(cases, session):
    results = {}
    for case_id, item in cases.items():
        base = item["base"]
        data = request(item)
        eligibility, why = route(item)
        if session.mode == "deterministic":
            row = dict(original_verdict=base["verdict"], verdict=base["verdict"],
                       original_permission=base["permission"], permission=base["permission"],
                       eligibility=eligibility, routing_reason=why, review={"status": "disabled"},
                       next_action=base["next_action"], review_codes=[],
                       active_daily_budget_micros=(base.get("daily_budget_micros")
                                                   if base["verdict"] == "APPROVE" else None))
        else:
            review = session.get(data) if eligibility != "none" else {"status": "skipped"}
            row = hybrid(item, review)
        results[case_id] = dict(row, input_digest=digest(data), input=data["input"],
                                as_of=base["as_of"], source_proposal_id=base["proposal_id"],
                                original_policy=base["policy_version"], original_reasons=base["reason_codes"])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("deterministic", "replay", "live"), default="deterministic")
    parser.add_argument("--case", help="Restrict to one development submission, e.g. d01")
    parser.add_argument("--max-requests", type=int, default=0, help="Required in live mode, 1–20")
    parser.add_argument("--timeout", type=int, default=20, help="SDK timeout in seconds, 1–120")
    args = parser.parse_args()
    try:
        session = Session(args.mode, max_requests=args.max_requests, timeout=args.timeout)
    except ValueError as exc:
        parser.error(str(exc))
    cases = dict(examples(demo.run(42)))
    if args.case:
        if args.case not in cases:
            parser.error("Unknown development case")
        cases = {args.case: cases[args.case]}
    results = evaluate(cases, session)
    output = dict(synthetic=True, seed=42, mode=session.mode, model=MODEL, rubric=RUBRIC,
                  questions=QUESTIONS, cases=results)
    path = Path("outputs/qualitative_development.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(output, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Synthetic development | {session.mode} | M2 to final | {path}")
    for key, r in results.items():
        status = r["review"]
        print(f"{key} {r['eligibility']:<11} {r['original_verdict']:>7} -> {r['verdict']:<7} "
              f"{status['status']:<12} {status.get('error', '')} {', '.join(r['review_codes'])}".rstrip())


if __name__ == "__main__":
    main()
