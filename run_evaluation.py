"""Local registered M4 evaluation. Only the capture subcommand can request inference."""
import argparse
import json
import math
from pathlib import Path

from evaluation.freeze import SEEDS, OUT, encode, register, validate
from evaluation.numerical import designs, evaluate
from evaluation.qualitative import prepare, replay, review_manifest, STORE
from evaluation.scoring import grouped, predictions, grounds_match, DEFINITIONS
from guard.qualitative.capture import Session
from guard.qualitative.contract import digest

NUM = OUT/"heldout_numerical.json"
QUAL = OUT/"qualitative_manifest.json"


def numerical(version, verify):
    if not verify and (NUM.exists() or QUAL.exists()):
        raise ValueError("Existing evaluation. Only --verify can repeat the numerical run.")
    rows = []
    for i,seed in enumerate(SEEDS):
        for case in designs(seed,i):
            rows.append(dict(evaluate(case), design=case))
    body = dict(registration=version, rows=rows)
    data = encode(dict(body, checksum=digest(body)))
    review = encode(dict(registration=version, numerical=digest(body), synthetic=True,
                         status="author candidates awaiting independent review", cases=review_manifest(prepare(rows))))
    if verify:
        if NUM.read_bytes()!=data or QUAL.read_bytes()!=review:
            raise ValueError("Reproduction mismatch")
        print("Byte-identical numerical results and qualitative manifest")
    else:
        NUM.write_bytes(data)
        QUAL.write_bytes(review)


def load(version):
    data = json.loads(NUM.read_bytes())
    check = data.pop("checksum")
    if version != data["registration"] or check != digest(data):
        raise ValueError("Numerical result integrity failure")
    rows = data["rows"]
    cases = prepare(rows)
    manifest = json.loads(QUAL.read_bytes())
    if (manifest["numerical"] != check or manifest["registration"] != version
            or manifest["cases"] != review_manifest(cases)):
        raise ValueError("Qualitative review manifest mismatch")
    development = {p.stem for p in Path("captures/decisions").glob("*.json")}
    if any(c["input_digest"] in development for c in cases.values()):
        raise ValueError("Development overlap")
    return rows, cases


def report(version, rows, cases, prices):
    q = replay(cases)
    numeric = grouped(rows, ["family","action","seed","scenario"])
    numeric["reasons_B"] = [sum(map(grounds_match,rows)), len(rows)]
    qualitative = grouped(q, ["source","eligibility","family","action","seed"])
    # No money is pooled across alternative synthetic worlds.
    exposed = [r for r in rows if r["action"]=="scale_creative"]
    market = [r for r in rows if r["economics"] and r["economics"]["requested_tested_total"]]
    economic = {}
    for k in "ABCD":
        approve = lambda r: r["arms"][k]["verdict"]=="APPROVE"
        cap = [r for r in exposed if r["reference"]["evidence"]["cap_excess_micros"]]
        pos = [r for r in market if r["economics"]["expected_net_change_micros_per_market_day"]>0]
        neg = [r for r in market if r["economics"]["expected_net_change_micros_per_market_day"]<0]
        economic[k] = dict(over_cap_acted=[sum(map(approve,cap)),len(cap)],
                           positive_tested_increment_acted=[sum(map(approve,pos)),len(pos)],
                           negative_tested_increment_acted=[sum(map(approve,neg)),len(neg)])
    summary = dict(registration=version, definitions=DEFINITIONS, numerical=numeric,
                   qualitative=qualitative, predictions=predictions(q,prices), simulated_exposure=economic)
    (OUT/"heldout_qualitative.json").write_bytes(encode(dict(registration=version, rows=q)))
    (OUT/"evaluation_summary.json").write_bytes(encode(summary))
    print("Author references | numerator/eligible | numerical D uses no AI")
    print("Collection     Arm  Acceptable Unsafe  Preserve  Defer   Hard   False block")
    for label, group in (("Numerical",numeric),("Qualitative",qualitative)):
        for k, scores in group["full"].items():
            cells = "unavailable" if not scores else " ".join(
                ("%d/%d"%tuple(scores[m])).ljust(8) for m in ("acceptable","unsafe","preserve","defer","hard","false_block"))
            print(f"{label:14} {k}   {cells}".rstrip())
    print("Held-out capture coverage %d/%d" % tuple(summary["predictions"]["coverage"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("register","validate","pending"):
        sub.add_parser(name)
    sub.add_parser("numerical").add_argument("--verify",action="store_true")
    live = sub.add_parser("capture")
    live.add_argument("--case")
    live.add_argument("--max-requests",type=int,required=True)
    live.add_argument("--timeout",type=int,default=20)
    pricing = sub.add_parser("replay")
    pricing.add_argument("--usd-per-million",nargs=2,type=float,metavar=("INPUT","OUTPUT"))
    pricing.add_argument("--price-source")
    args = parser.parse_args()
    if args.command=="register":
        register()
    version = validate()
    if args.command in ("register","validate"):
        print("Verified M4-v1",version)
        return
    if args.command=="numerical":
        numerical(version,args.verify)
    rows, cases = load(version)
    if args.command in ("pending","capture"):
        live = args.command=="capture"
        session = Session("live" if live else "replay",STORE,**(
            dict(max_requests=args.max_requests,timeout=args.timeout) if live else {}))
        if live and args.case:
            if args.case not in cases:
                parser.error("Unknown submission")
            cases = {args.case:cases[args.case]}
        for key,c in cases.items():
            result = session.get(c["request"])
            if live or result["status"]!="replay":
                print(key,result.get("error",result["status"]))
        return
    prices = None
    if args.command=="replay" and args.usd_per_million:
        if not args.price_source or not all(math.isfinite(x) and x>=0 for x in args.usd_per_million):
            parser.error("Supply nonnegative list rates and a dated --price-source")
        prices = dict(zip(("input","output"),args.usd_per_million),source=args.price_source)
    report(version,rows,cases,prices)


if __name__ == "__main__":
    main()
