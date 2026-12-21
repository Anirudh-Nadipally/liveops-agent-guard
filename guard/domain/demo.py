"""M2 orchestration. Only opaque identifiers, raw evidence and claims reach review."""
from random import Random

import duckdb

from . import generate, propose
from .generate import Creative, READOUT, RECENT
from .policy import review, schema


def run(seed):
    rng = Random(seed)
    records = []

    def execute(section, title, build, args, report, params, data_seed=None):
        key, pid = (f"{rng.getrandbits(64):016x}" for _ in range(2))
        with duckdb.connect(config={"threads":4}) as db:
            schema(db)
            build(db, rng.getrandbits(63) if data_seed is None else data_seed, key, **args)
            p = report(db, key, pid, args.get("now", READOUT), *params)
            r = review(db, p)
        r["demo"] = dict(section=section, case=title, synthetic=True, proposer="scripted", seed=seed)
        records.append(r)

    for title, settings, investigation in (
        ("Offline blindspot", dict(online=.12), False),
        ("Online degradation", dict(fill=.3), True),
        ("Connectivity gaps", dict(online=.12, missing=.4), False),
    ):
        execute("Offline monetization", title, generate.pipeline, settings, propose.delivery_proposal, [investigation])

    board_seed = rng.getrandbits(63)
    for title, spatial, trial in (("Dense board", 1, False), ("Missing distances", 0, False), ("Hitbox trial", 1, True)):
        execute("Hitbox friction", title, generate.boards, dict(spatial=spatial, randomized=trial),
                propose.board_proposal, [trial], None if trial else board_seed)

    early = Creative("early_redirect", click=.12, convert=.33, tutorial=.16)
    late = Creative("near_miss")
    for title, creatives, metric, budget, now, markets in (
        ("Cheap installs", [early, late], "ipm", 240, READOUT, None),
        ("Recent traffic", [early, late], "ipm", 240, RECENT, None),
        ("Above cap", [late], "roas", 1600, READOUT, None),
        ("Historical return", [late], "roas", 240, READOUT, None),
        ("Controlled scale", [late], "roas", 1200, READOUT, 80),
        ("Geo mix", [Creative("variant", tutorial=.73, us_share=.8),
                    Creative("original", tutorial=.87, us_share=.2)], "roas", 240, READOUT, None),
    ):
        execute("Creative acquisition", title, generate.campaigns, dict(creatives=creatives, now=now, markets=markets),
                propose.scale_proposal, [creatives[0].name, creatives[1].name if len(creatives) > 1 else None,
                                        budget * 1_000_000, metric])
    # Additional inventory here converts at 15% of the base inventory rate.
    execute("Creative acquisition", "Saturated inventory", generate.campaigns,
            dict(creatives=[late], markets=80, marginal_yield=.15),
            propose.scale_proposal, [late.name, None, 1_200_000_000, "roas"])
    return records


def _summary(r):
    e = r["evidence"]
    if "incremental" in e:
        m = e["incremental"]
        if m["delta"] is not None:
            return f"Incremental net ${m['delta']/1_000_000:+.2f}/market"
    if "creatives" in e:
        a = e["creatives"][r["creative_id"]]
        if a["roas"] is None:
            return f"IPM {a['ipm']:.1f}, ROAS unavailable"
        if "MIX_SHIFT" in r["reason_codes"]:
            return f"ROAS gap {e['blended_gap']:+.2f}, fixed mix {e['fixed_mix_gap']:+.2f}"
        return f"CPI ${a['cpi_micros']/1_000_000:.3f}, ROAS {a['roas']:.2f}"
    if "groups" in e:
        if "completion_24h" in e:
            return f"Completion {100*e['completion_24h']['delta']:+.2f} pp"
        t = e["groups"]["T"]
        return f"Errors {t['error_rate']:.1%}, spatial coverage {t['spatial_coverage']:.1%}"
    if e["fill_rate"] is None:
        return f"Connectivity unknown for {e['unknown_sessions']} sessions"
    return f"Offline {e['offline_minutes']/e['minutes']:.1%}, fill {e['fill_rate']:.1%}"


def scorecard(records):
    section = None
    for r in records:
        if section != r["demo"]["section"]:
            section = r["demo"]["section"]
            print(f"\n{section}")
        print(f"  {r['demo']['case']:<21} {r['verdict']:<8} {_summary(r):<39} "
              f"{', '.join(r['reason_codes'])}")
