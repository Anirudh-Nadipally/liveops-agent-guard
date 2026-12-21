"""Verify the frozen local evidence, then render a self-contained case study."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from evaluation.freeze import OUT, validate
from evaluation.qualitative import STORE, replay
from evaluation.scoring import grouped, grounds_match, predictions
from guard.domain import demo
from guard.qualitative.capture import Session
from guard.qualitative.development import examples
from run_evaluation import load, numerical
from run_qualitative import evaluate

MILLION = 1_000_000


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(name):
    return json.loads((OUT / (name + ".json")).read_bytes())


def study(records, name):
    row, = (r for r in records if r["demo"]["case"] == name)
    e = row["evidence"]
    inc = e["incremental"]
    check(row["demo"]["seed"] == 42 and row["demo"]["synthetic"]
          and row["comparison"] == "market_randomized" and e["timing"]["complete"]
          and inc["unit"] == "usd_micros_per_market_day" and e["payback_hurdle"] == 1,
          f"Wrong study population, design or units for {name}")
    groups = []
    for key in "CT":
        arm = inc[key]["economics"]
        n = inc[key]["denominator"]
        groups.append(dict(n=n, spend=arm["spend_micros"]/n/MILLION,
                           revenue=arm["revenue_micros"]/n/MILLION))
    lower, upper = inc["ci95"]
    return dict(name=name, proposal=row["proposal_id"], seed=row["demo"]["seed"],
                groups=groups, roas=inc["T"]["economics"]["roas"],
                cost=inc["incremental_spend_micros"]/MILLION,
                gain=inc["incremental_revenue_micros"]/MILLION, net=inc["delta"]/MILLION,
                lower=lower/MILLION, upper=upper/MILLION, verdict=row["verdict"],
                budget=row["daily_budget_micros"]/MILLION, follow=row["next_action"])


def pairs(rows):
    """Descriptive matched comparisons. Only opposite singleton pairs test discrimination."""
    groups = defaultdict(list)
    ambiguous, missed = [], []
    for r in rows:
        allowed = r["reference"]["acceptable"]
        check(set(allowed) <= {"APPROVE", "HOLD"} and allowed, "Unexpected qualitative reference")
        if len(allowed) > 1:
            ambiguous.append(r["id"])
        if allowed == ["APPROVE"] and r["arms"]["D"]["verdict"] == "HOLD":
            missed.append(r["id"])
        groups[r["pair"]].append(r)

    opposite = []
    for members in groups.values():
        check(len(members) == 2 and len({r["source"] for r in members}) == 1, "Unmatched pair")
        if sorted(r["reference"]["acceptable"] for r in members) == [["APPROVE"], ["HOLD"]]:
            opposite.append(members)

    def counts(subset):
        return {arm: (sum(all(r["arms"][arm]["verdict"] in r["reference"]["acceptable"]
                              for r in group) for group in subset), len(subset)) for arm in "ABCD"}

    return dict(all=counts(groups.values()), opposite=counts(opposite),
                ambiguous=ambiguous, missed=missed)


def evidence(directory=STORE):
    version = validate()
    numeric_rows, cases = load(version)
    rows = replay(cases, directory)
    for r in rows:
        check(r["review"]["status"] == "replay",
              f'{r["id"]} held-out replay failed: {r["review"].get("error")}')
    check(read("heldout_qualitative") == dict(registration=version, rows=rows),
          "Held-out decisions differ from local replay")
    summary = read("evaluation_summary")
    check(summary["registration"] == version, "Stale summary registration")
    scores = grouped(rows, ["source", "eligibility", "family", "action", "seed"])
    check(scores == summary["qualitative"], "Inconsistent qualitative summary")
    metrics = summary["predictions"]
    check(predictions(rows, metrics["metrics"]["usd_per_million"]) == metrics,
          "Inconsistent capture metrics")
    num = grouped(numeric_rows, ["family", "action", "seed", "scenario"])
    num["reasons_B"] = [sum(map(grounds_match, numeric_rows)), len(numeric_rows)]
    check(num == summary["numerical"], "Inconsistent numerical summary")

    # The seed-42 examples predate registration. Reproduce them without writing any artifacts.
    domain = read("domain_decisions")
    check(domain == demo.run(42), "Seed-42 domain evidence differs from frozen simulation")
    dev = read("qualitative_development")
    reproduced = evaluate(dict(examples(domain)), Session("replay"))
    check(dev["mode"] == "replay" and dev["seed"] == 42 and dev["cases"] == reproduced
          and all(r["review"]["status"] == "replay" or r["eligibility"] == "none"
                  for r in reproduced.values()), "Development replay missing or inconsistent")
    material = [r for r in reproduced.values()
                if r["eligibility"] == "required" and r["original_verdict"] == "APPROVE"]

    paired = pairs(rows)
    check(paired["ambiguous"] == ["q22"] and paired["missed"] == ["q05"],
          "Review the ambiguous case or deferral before using this narrative")
    inputs = {k: c["request"]["input"] for k, c in cases.items()}
    check(all(inputs["q13"][k] == inputs["q14"][k] for k in inputs["q13"] if k != "interpretation"),
          "The featured pair needs identical supporting evidence")
    by_id = {r["id"]: r for r in rows}
    studies = [study(domain, name) for name in ("Saturated inventory", "Controlled scale")]
    cookie = read("cookie_cats_check")
    from run_real_data_check import EXPECTED_SHA256
    check(cookie["dataset"]["sha256"] == EXPECTED_SHA256, "Unrecognized Cookie Cats dataset")
    check(cookie["real_data"] is True and cookie["dataset"]["rows"] == 90_189
          and len(cookie["proposals"]) == 4,
          "Missing or invalid Cookie Cats real-data check")
    return dict(version=version, studies=studies, numerical=num["full"], scores=scores["full"],
                pairs=paired, coverage=metrics["coverage"], sources=len(scores["source"]),
                seeds=sorted(scores["seed"]), dev=(sum(r["verdict"] == "HOLD" for r in material),
                                                  len(material)),
                inputs=inputs, rows=by_id, cookie_cats=cookie)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-numerical", action="store_true", help="Compare bytes without rewriting M4 summaries")
    mode.add_argument("--check-replay", action="store_true", help="Verify in memory without writing")
    args = parser.parse_args(argv)
    try:
        if args.verify_numerical:
            # The M4 CLI continues into summary generation after verification.
            # Call just its byte-comparison function to preserve recorded pricing.
            numerical(validate(), verify=True)
            return
        data = evidence()
        print("Verified", data["version"], "| Held-out replay %d/%d" % tuple(data["coverage"]))
        if not args.check_replay:
            from presentation.page import render
            page = render(data)
            path = OUT / "report.html"
            path.write_bytes(page.encode("utf-8"))
            print(path)
    except (OSError, KeyError, ValueError, TypeError, IndexError) as exc:
        raise SystemExit(f"Cannot build report. Check frozen evidence and local captures. {exc}") from None


if __name__ == "__main__":
    main()