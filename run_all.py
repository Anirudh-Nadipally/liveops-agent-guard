"""Offline M1 and M2 demonstrations. All actions are scripted recommendations only."""
import argparse
import json
from pathlib import Path
from random import Random

import duckdb

from guard.domain import demo
from guard.proposer import propose
from guard.review import review
from guard.sensitivity import sensitivity
from guard.simulate import EARLY_LOOK, GAME, READOUT, Settings, simulate

CASES = (
    ("Exposed only", "exposed", Settings(), READOUT),
    ("Early look", "assigned", Settings(), EARLY_LOOK),
    ("Activity join", "fanout", Settings(), READOUT),
    ("Allocation", "assigned", Settings(treatment_probability=.56), READOUT),
    ("D7 damage", "assigned", Settings(exposed_return_shift=-.12), READOUT),
    ("Standard", "assigned", Settings(), READOUT),
)


def run(seed):
    rng = Random(seed)
    records = []
    for title, report, settings, as_of in CASES:
        experiment, proposal_id = (f"{rng.getrandbits(64):016x}" for _ in range(2))
        with duckdb.connect(config={"threads": 4}) as db:
            simulate(db, rng.getrandbits(63), experiment, settings, as_of)
            proposal, totals = propose(db, GAME, experiment, as_of, proposal_id, report)
            decision = review(db, proposal)
        # Attach demonstration context only after the policy has returned.
        decision["demo"] = dict(
            case=title, seed=seed, synthetic=True, proposer="scripted",
            report_query_id=f"proposer.measure:{report}:v1",
            reported_arms={k: dict(numerator=s, denominator=n) for k, (s, n) in totals.items()},
        )
        records.append(decision)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    seed = parser.parse_args().seed
    records = run(seed)
    path = Path("outputs/decisions.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(records, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(f"M1 experiment verification | synthetic arrow puzzle | scripted proposals | seed {seed} | T minus C | advice only")
    print("Case             C / T assigned   Claim µUSD   ITT µUSD    D7 pp   Verdict  Reasons")
    for r in records:
        e = r["evidence"]
        counts = e["roster"]
        sizes = f"{counts['C']} / {counts['T']}"
        rev, ret = e["revenue_d0_d7"], e["retention_d7"]
        revenue = f"{rev['delta']:+,.1f}" if rev else "—"
        retention = f"{100 * ret['delta']:+.3f}" if ret else "—"
        print(f"{r['demo']['case']:<16} {sizes:>13} {float(r['claim']['value']):>12,.1f} "
              f"{revenue:>10} {retention:>8}   {r['verdict']:<8} {', '.join(r['reason_codes'])}")
    print(f"Claims use the proposed scope. ITT uses assigned installs. Full evidence in {path}")

    paired = sensitivity(seed)
    paired_path = path.with_name("sensitivity.json")
    paired_path.write_text(json.dumps(paired, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print("\nPaired synthetic sensitivity | descriptive T minus C | revenue in µUSD per player")
    print("Exit/ad    Early receipts   D0 only   D1–7 only   Full ITT   Exposed only    D7 pp")
    for s in paired:
        print(f"{s['early_exit']:>7.0%} {s['early_receipts_delta']:>17,.1f} {s['d0_delta']:>9,.1f} "
              f"{s['later_delta']:>11,.1f} {s['itt_delta']:>10,.1f} {s['exposed_delta']:>14,.1f} "
              f"{100*s['retention_delta']:>+8.3f}")
    print(f"Early receipts are incomplete. The 50% exit rate is a stress case. Details in {paired_path}")

    domain = demo.run(seed)
    domain_path = path.with_name("domain_decisions.json")
    domain_path.write_text(json.dumps(domain, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print("\nM2 | synthetic evidence | independent checks of scripted proposals")
    demo.scorecard(domain)
    print(f"Full M2 evidence in {domain_path}")


if __name__ == "__main__":
    main()
