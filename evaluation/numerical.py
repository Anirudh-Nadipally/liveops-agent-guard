"""M4 registered designs. Each snapshot has its own game database and independent stream."""
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal
from random import Random

import duckdb

from guard import proposer, review, simulate
from guard.domain import generate as g, policy, propose
from .oracle import reference

SCOPE = {"change_ad_gate_20_to_5": "gate_5", "investigate_fill": "investigation_only",
         "raise_difficulty": "raise_difficulty", "replicate_board": "copy_board",
         "enable_forgiving_hitbox": "tested_board_only", "scale_creative": "requested_day"}


def arm(p, verdict, permission=None):
    active = verdict == "APPROVE"
    return dict(verdict=verdict, permission=(permission or SCOPE[p["action"]]) if active else "none",
                daily_micros=p.get("daily_budget_micros") if active else None)


def intent(p):
    # The M1 script adds the rollout sentence strictly on a positive reported contrast.
    rollout = p["action"] != "change_ad_gate_20_to_5" or Decimal(p["claim"]["value"]) > 0
    return arm(p, "APPROVE" if rollout else "HOLD")


def arms(p, decision, required=False):
    b = arm(p, decision["verdict"], decision.get("permission"))
    c = arm(p, "HOLD") if required and b["verdict"] == "APPROVE" else b
    return {"A": intent(p), "B": b, "C": c, "D": None if required else b}


def designs(seed, index):
    """Discrete parameter grids rotated across seed blocks. No outcome-dependent selection."""
    rng = Random(seed)
    plan = []
    def choose(*values):
        return values[index % len(values)]

    def add(family, name, **params):
        plan.append(dict(seed=seed, family=family, name=name, stream=rng.getrandbits(63),
                         key=f"{rng.getrandbits(64):016x}", pid=f"{rng.getrandbits(64):016x}", params=params))

    def gate(name, report="assigned", age=264, delay=0, **kw):
        add("gate", name, report=report, age=age, delay=delay, settings=asdict(simulate.Settings(**kw)))

    gate("response", installs=16000, connectivity=choose(.43,.78,.95), early_extension=choose(.24,.06,.38,.18),
         early_exit=choose(.02,.08,0), exposed_return_shift=choose(.04,0,.018))
    gate("tradeoff", installs=10000, early_exit=choose(.18,.39,.64,.12), connectivity=choose(.52,.91),
         exposed_return_shift=choose(-.055,-.02,.01,-.09))
    gate("selection", "exposed", installs=8500, connectivity=choose(.22,.64,.98),
         early_exit=choose(.04,.35,.57), early_extension=choose(.03,.21))
    gate("aggregation", "fanout", installs=6500, connectivity=choose(.19,.55,.97,.41),
         early_extension=choose(.32,.01,0), early_exit=choose(.01,.34,.61),
         treatment_probability=choose(.5,.53,.5))
    gate("allocation", age=choose(96,264,264), installs=5400, treatment_probability=choose(.55,.48,.532,.42),
         early_exit=choose(.03,.29))
    gate("receipt", installs=choose(780,4400,5300,810), delay=choose(0,96,72,0),
         early_extension=.29, connectivity=choose(.08,.48,.88))
    add("delivery","offline", investigate=False, n=choose(220,390), online=choose(.04,.23,.39),
        request=choose(.88,.99), fill=.86, render=choose(.91,.72), missing=0, minutes_factor=choose(2,3,1))
    add("delivery","inventory", investigate=True, n=310, online=choose(.31,.8,.94),
        request=choose(.92,.76), fill=choose(.24,.48,.61), render=.93, missing=0, minutes_factor=1)
    add("delivery","diagnosis", investigate=True, n=choose(180,360), online=choose(.032,.73,.65,.4),
        request=choose(.93,.54,.85), fill=choose(.46,.83,.42,.72), render=.85,
        missing=choose(0,0,.19,0), minutes_factor=1)
    add("board","dense", randomized=False, n=1900, logic=choose(.09,.38,.23),
        crowding=choose(.15,.44,.56,.09), spatial=choose(.74,.95,.2,.99))
    add("board","trial", randomized=True, n=choose(7800,6100,8600,9200),
        logic=choose(.1,.28,.18,.39), crowding=choose(.39,.27,.55,.08), spatial=choose(.91,.99))
    def media(name, creative, other=None, markets=None, test=16, base=9, marginal=.88,
              budget=None, age=13, fault=None, metric="roas"):
        add("acquisition", name, creatives=[asdict(x) for x in (creative, other) if x], markets=markets,
            test=test*10**6, base=base*10**6, marginal_yield=marginal, age=age, fault=fault,
            budget=(budget or markets*test)*10**6, metric=metric)

    media("composition", g.Creative("x",choose(.11,.075),.29,choose(.18,.65,.78),choose(.88,.67,.32)),
          g.Creative("y",.079,.24,.89,choose(.21,.47,.71)), budget=390, metric=choose("ipm","roas"))
    media("horizon", g.Creative("x",.092,.26,.78,.61), age=choose(6,13,9,7),
          budget=choose(1800,1500,700,1575), fault=choose(None,None,None,"invoice"))
    media("credit", g.Creative("x",.07,.21,.85,.37), markets=64, test=14,
          fault=choose("duplicate","missing","invoice","missing_invoice","missing_money"))
    media("increment", g.Creative("x",.093,.29,choose(.84,.93),choose(.47,.74,.36)),
          markets=choose(68,80,72), marginal=choose(.89,.98,.83), test=choose(17,16), base=choose(8,11))
    media("elasticity", g.Creative("x",choose(.081,.099),.26,choose(.84,.71),choose(.37,.67)),
          markets=choose(76,64,52,84,66), marginal=choose(.11,.51,.78,.33,.93), test=choose(14,17),
          budget=choose(None,None,None,1050,None))
    return plan


def snapshot(db, case):
    seed, key, pid = (case[k] for k in ("stream","key","pid"))
    args = case["params"].copy()
    family = case["family"]
    if family == "gate":
        now = simulate.START + timedelta(hours=args["age"])
        simulate.simulate(db, seed, key, simulate.Settings(**args["settings"]), now)
        if args["delay"]:
            lag = timedelta(hours=args["delay"])
            db.execute("UPDATE experiments SET watermark=watermark-?", [lag])
            db.execute("UPDATE level_events SET received_at=received_at+? WHERE NOT online", [lag])
        return proposer.propose(db, simulate.GAME, key, now, pid, args["report"])[0]
    policy.schema(db)
    if family == "board":
        g.boards(db, seed, key, **args)
        return propose.board_proposal(db, key, pid, g.READOUT, args["randomized"])
    if family == "delivery":
        investigate, factor = args.pop("investigate"), args.pop("minutes_factor")
        g.pipeline(db, seed, key, **args)
        db.execute("UPDATE sessions SET minutes=minutes*?", [factor])
        return propose.delivery_proposal(db, key, pid, g.READOUT, investigate)
    now = g.START + timedelta(days=args.pop("age"))
    creatives = [g.Creative(**x) for x in args.pop("creatives")]
    budget, metric, fault = args.pop("budget"), args.pop("metric"), args.pop("fault")
    g.campaigns(db, seed, key, creatives, now=now, **args)
    if fault in ("invoice","missing_invoice"):
        db.execute("UPDATE billing SET billed_micros=billed_micros+250000 WHERE network='alpha'")
    if fault in ("missing","missing_invoice"):
        db.execute("DELETE FROM attribution WHERE player_id=(SELECT min(player_id) FROM attribution)")
    if fault == "duplicate":
        db.execute("INSERT INTO attribution SELECT * FROM attribution ORDER BY player_id LIMIT 1")
    if fault == "missing_money":
        db.execute("UPDATE billing SET billed_micros=NULL WHERE network='alpha'")
    return propose.scale_proposal(db, key, pid, now, "x", "y" if len(creatives)>1 else None, budget, metric)


def evaluate(case):
    with duckdb.connect(config={"threads": 2}) as db:
        p = snapshot(db, case)
        truth = reference(db, p)
        judge = review if "experiment_id" in p else policy
        result = judge.review(db, p)
    econ = None
    params = case["params"]
    if params.get("markets"):
        econ = dict(expected_net_change_micros_per_market_day=expectation(params),
                    requested_tested_total=params["budget"] == params["markets"]*params["test"],
                    interpretation="Synthetic expected D0-D7 contribution at tested increment only. No realized savings.")
    return dict(economics=econ, id=case["pid"], seed=case["seed"], family=case["family"], scenario=case["name"],
                action=p["action"], proposal=p, reference=truth, deterministic=result, arms=arms(p, result))


def expectation(params):
    """Synthetic structural expectation per market, separate from evidence and adjudication.
    Idealize keyed draws as independent uniforms. Uniform 12..20 views and half-open
    integer impression prices give 16 views and mean unit revenue of face minus .5.
    """
    creative, = params["creatives"]
    def net(cost):
        us = round(cost * creative["us_share"])
        value = (us//4000)*34999.5 + ((cost-us)//4000)*14999.5
        reach = params["base"] + params["marginal_yield"]*(cost-params["base"])
        return value*creative["click"]*creative["convert"]*(reach/cost)*creative["tutorial"]*16-cost
    return round(net(params["test"])-net(params["base"]))
