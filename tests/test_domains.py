import json
from copy import deepcopy

import duckdb
import pytest

from guard.domain import generate, propose
from guard.domain.policy import review, schema


@pytest.fixture(scope="module")
def decisions():
    from guard.domain.demo import run
    return run(42)


def test_operational_diagnoses(decisions):
    blind, degraded, missing = decisions[:3]
    e = blind["evidence"]
    assert e["offline_minutes"] > e["online_minutes"] and e["weak_stages"] == []
    assert blind["verdict"] == "HOLD" and "UNSUPPORTED_DIFFICULTY" in blind["reason_codes"]
    assert degraded["verdict"] == "APPROVE" and degraded["action"] == "investigate_fill"
    assert degraded["evidence"]["weak_stages"] == ["fill"]
    assert degraded["evidence"]["fill_rate"] < degraded["evidence"]["floor"]["fill"]
    assert missing["verdict"] == "HOLD" and "MISSING_CONNECTIVITY" in missing["reason_codes"]
    assert missing["evidence"]["unknown_minutes"] > 0


def test_board_diagnoses(decisions):
    dense, sparse, trial = decisions[3:6]
    assert dense["verdict"] == "HOLD" and dense["reason_codes"] == ["AMBIGUOUS_FRICTION"]
    c, t = (dense["evidence"]["groups"][k] for k in "CT")
    for field in ("error_rate", "hearts", "near_fraction", "views"):
        assert t[field] > c[field]
    assert "SPATIAL_GAPS" in sparse["reason_codes"]
    assert sparse["evidence"]["groups"]["T"]["near_fraction"] is None
    assert sparse["evidence"]["groups"]["T"]["views"] == t["views"]
    assert trial["verdict"] == "APPROVE"
    assert trial["evidence"]["completion_24h"]["ci95"][0] > 0


def test_economic_evidence(decisions):
    cheap, recent, cap, history, controlled, mix = decisions[6:12]
    def pair(r):
        return [r["evidence"]["creatives"][r[k]] for k in ("creative_id", "reference_id")]
    a, b = pair(cheap)
    assert a["ipm"] > b["ipm"] and a["cpi_micros"] < b["cpi_micros"]
    assert a["tutorial_rate"] < b["tutorial_rate"] and a["roas"] < 1 < b["roas"]
    assert "BELOW_HURDLE" in cheap["reason_codes"] and cheap["verdict"] == "HOLD"
    assert "IMMATURE" in recent["reason_codes"]
    assert recent["evidence"]["creatives"][recent["creative_id"]]["roas"] is None
    assert cap["verdict"] == "BLOCK" and "CAP_EXCEEDED" in cap["reason_codes"]
    assert history["reason_codes"] == ["NO_INCREMENTAL_TEST"]
    assert controlled["verdict"] == "APPROVE" and controlled["evidence"]["incremental"]["ci95"][0] > 0
    a, b = pair(mix)
    assert mix["verdict"] == "HOLD" and "MIX_SHIFT" in mix["reason_codes"]
    assert a["roas"] > b["roas"] and a["standard_roas"] < b["standard_roas"]
    for item in (a, b):
        assert item["standard_roas"] == pytest.approx(sum(g["roas"] for g in item["geo"].values()) / 2)


def test_repeatable_and_explained(decisions):
    from guard.domain.demo import run
    assert json.dumps(decisions, sort_keys=True, allow_nan=False) == json.dumps(run(42), sort_keys=True, allow_nan=False)
    for r in decisions:
        assert r["evidence"]["source_query_id"] and r["evidence"]["timing"]["readout"]
        assert r["limitations"] and r["next_action"] and r["reason_codes"]
        assert "METRIC_MISMATCH" not in r["reason_codes"]


def test_opaque_identifiers_and_rejected_inputs():
    with duckdb.connect() as db:
        schema(db)
        generate.pipeline(db, 44, "x", fill=.2)
        p = propose.delivery_proposal(db, "x", "p", generate.READOUT, True)
        original = review(db, p)
        db.execute("UPDATE studies SET study_id='renamed'; UPDATE assignments SET experiment_id='renamed'")
        renamed = review(db, dict(p, study_id="renamed", proposal_id="new"))
        assert original["evidence"] == renamed["evidence"] and original["verdict"] == renamed["verdict"]
        bad = deepcopy(p)
        bad["claim"]["metric"] = "SELECT 1"
        for proposal in (bad, dict(p, scenario="win"), dict(p, as_of="2026-01-01")):
            with pytest.raises(ValueError):
                review(db, proposal)


def test_saturated_market_has_positive_average_but_losing_increment(decisions):
    r = decisions[12]
    m = r["evidence"]["incremental"]
    assert m["T"]["economics"]["roas"] > 1 and m["C"]["economics"]["roas"] > 1
    assert m["ci95"][1] < 0 and m["incremental_revenue_micros"] < m["incremental_spend_micros"]
    assert r["verdict"] == "BLOCK" and "HARM" in r["reason_codes"]


def test_review_sees_registered_facts_only(monkeypatch):
    from guard.domain import demo
    received = []
    def inspect(db, p):
        assert not set(p).intersection({"demo", "seed", "expected", "scenario", "settings"})
        assert db.sql("SELECT getvariable('synthetic_seed')").fetchone() == (None,)
        assert not {"intent", "moves", "recruits"}.intersection(r[0] for r in db.sql("SHOW TABLES").fetchall())
        received.append(p["proposal_id"])
        return review(db, p)
    monkeypatch.setattr(demo, "review", inspect)
    rows = demo.run(43)
    assert received == [r["proposal_id"] for r in rows]
    assert all(r["demo"]["case"] not in r["rationale"] for r in rows)


def test_independent_raw_market_reconstruction():
    from collections import Counter
    from statistics import mean, variance
    from math import sqrt

    with duckdb.connect() as db:
        schema(db)
        generate.campaigns(db, 44, "s", [generate.Creative("custom")], markets=80)
        p = propose.scale_proposal(db, "s", "p", generate.READOUT, "custom", None, 1_200_000_000, "roas")
        result = review(db, p)
        market = {}
        cost, revenue = Counter(), Counter()
        for cell, unit, amount in db.sql("SELECT cohort_id,market_id,spend_micros FROM spend").fetchall():
            market[cell] = unit
            cost[unit] += amount
        links = dict(db.sql("SELECT player_id,cohort_id FROM attribution").fetchall())
        for player, amount in db.sql("SELECT player_id,revenue_micros FROM impressions").fetchall():
            revenue[market[links[player]]] += amount
        net = {"C":[], "T":[]}
        for unit, arm in db.sql("SELECT market_id,arm FROM market_arms").fetchall():
            net[arm].append(revenue[unit] - cost[unit])
        point = mean(net["T"]) - mean(net["C"])
        radius = 1.96 * sqrt(sum(variance(v) / len(v) for v in net.values()))
        e = result["evidence"]
        assert e["incremental"]["ci95"] == pytest.approx([point - radius, point + radius])
        assert e["billed_micros"] == sum(cost.values()) == e["spend_micros"]
        db.execute("UPDATE spend SET creative_id='other'; UPDATE players SET creative_id='other'; "
                   "UPDATE billing SET creative_id='other'; UPDATE market_arms SET creative_id='other'")
        renamed = review(db, dict(p, creative_id="other", proposal_id="arbitrary"))
        assert renamed["evidence"]["incremental"] == e["incremental"]
        assert renamed["verdict"] == result["verdict"]
