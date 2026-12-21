"""Behavioral verification of the unmodified production verifier on Cookie Cats data."""
from __future__ import annotations

import json

import pytest

import run_real_data_check as real


def test_cookie_cats_dataset_invariants_and_four_proposals(tmp_path):
    if not real.DATASET_PATH.exists():
        pytest.skip("Optional external CSV: see README for verified download")
    out = tmp_path / "cookie_cats_check.json"
    result = real.run(real.DATASET_PATH, output_path=out)

    ds = result["dataset"]
    assert ds["rows"] == 90_189
    assert ds["unique_userids"] == 90_189
    assert ds["arms"] == {"gate_30": 44_700, "gate_40": 45_489}
    assert ds["zero_round_players"] == 3_994
    assert ds["sha256"] == "5ab54d761fbddcd50de7b88e4eaf7837cba4569474f50c043a4d17ee342c46bd"
    assert "no revenue" in result["scope_limitations"].lower()
    assert (
        "non-inferiority not demonstrated: the 95% CI lower bound (-1.328 pp) falls below the -1.0 pp margin"
        in result["retention_non_inferiority_summary"]
    )

    by_id = {item["decision"]["proposal_id"]: item for item in result["proposals"]}
    assert len(by_id) == 4

    # Proposal 1: filtered activity claim misrepresented as ITT -> hard BLOCK METRIC_MISMATCH
    p1 = by_id["cookie_cats_p1_filtered_itt"]["decision"]
    assert p1["verdict"] == "BLOCK"
    assert "METRIC_MISMATCH" in p1["reason_codes"]
    assert p1["evidence"]["absolute_error"] > 0.0001

    # Proposal 2: zero-round players dropped under exposure_only -> HOLD SELECTION_BIAS
    p2 = by_id["cookie_cats_p2_zero_round_exposed"]["decision"]
    assert p2["verdict"] == "HOLD"
    assert "SELECTION_BIAS" in p2["reason_codes"]
    assert "SCOPE_UNKNOWN" in p2["reason_codes"]

    # Proposal 3: clean ITT claim recommending gate_40 -> HOLD driven independently by BOTH rules
    p3_item = by_id["cookie_cats_p3_clean_itt_rollout"]
    p3 = p3_item["decision"]
    p3_rules = p3_item["rule_breakdown"]
    assert p3["verdict"] == "HOLD"
    assert p3["reason_codes"] == ["UNCERTAIN"]
    assert p3["evidence"]["absolute_error"] < 1e-6
    assert p3_rules["roster_integrity"]["status"] == "PASS"
    assert p3_rules["fact_conflicts"]["status"] == "PASS"
    assert p3_rules["allocation_srm"]["status"] == "PASS"
    assert p3_rules["timing_maturity"]["status"] == "PASS"
    assert p3_rules["comparison_design"]["status"] == "PASS"
    assert p3_rules["claim_integrity"]["status"] == "PASS"
    assert p3_rules["retention_d7_non_inferiority"]["status"] == "HOLD"
    assert p3_rules["retention_d7_non_inferiority"]["reason"] == "UNCERTAIN"
    assert p3_rules["revenue_d0_d7_monetization"]["status"] == "HOLD"
    assert p3_rules["revenue_d0_d7_monetization"]["suppression"] == "SPARSE_EARNERS"
    assert p3_rules["revenue_d0_d7_monetization"]["reason"] == "UNCERTAIN"
    assert len(p3_rules["hold_drivers"]) == 2

    ret = p3["evidence"]["retention_d7"]
    assert ret["C"]["denominator"] == 44_700
    assert ret["T"]["denominator"] == 45_489
    assert ret["C"]["mean"] == pytest.approx(0.19020134, abs=1e-6)
    assert ret["T"]["mean"] == pytest.approx(0.18200004, abs=1e-6)
    assert ret["delta"] == pytest.approx(-0.0082013, abs=1e-6)
    assert ret["ci95"][0] < -0.01 < ret["ci95"][1] < 0
    assert ret["reason"] == "UNCERTAIN"

    rev = p3["evidence"]["revenue_d0_d7"]
    assert rev["ci95"] is None
    assert rev["suppression"] == "SPARSE_EARNERS"
    assert rev["positive_players"] == {"C": 0, "T": 0}

    alloc = p3["evidence"]["allocation"]
    assert alloc["chi_square"] == pytest.approx(6.902405, abs=1e-4)
    assert alloc["p"] == pytest.approx(0.008608, abs=1e-5)
    assert alloc["p_cutoff"] == 0.001
    assert alloc["reason"] is None

    # Proposal 4: clean ITT recommending keep gate_30 -> still HOLD (UNCERTAIN) under unmodified verifier
    p4_item = by_id["cookie_cats_p4_keep_gate_30"]
    p4 = p4_item["decision"]
    assert p4["verdict"] == "HOLD"
    assert p4["reason_codes"] == ["UNCERTAIN"]
    assert p4["evidence"]["absolute_error"] < 1e-6
    assert p4_item["keep_action_schema_check"]["accepted"] is False
    assert "Unsupported M1 action" in p4_item["keep_action_schema_check"]["error"]
    assert "SPARSE_EARNERS" in p4_item["why_not_approve"]

    # Output JSON round-trips cleanly
    assert json.loads(out.read_text(encoding="utf-8")) == result

def test_reject_unrecognized_dataset_before_parsing(tmp_path):
    path = tmp_path / 'different.csv'
    path.write_bytes(b'wrong')
    with pytest.raises(ValueError, match='SHA-256'):
        real.run(path, output_path=None)


def test_keep_action_is_not_a_rollout():
    from pathlib import Path
    saved = json.loads(Path('outputs/cookie_cats_check.json').read_text())
    p3, p4 = saved['proposals'][-2:]
    assert p3['decision']['action'] == p4['decision']['action'] == 'change_ad_gate_20_to_5'
    assert p3['decision']['evidence'] == p4['decision']['evidence']
    assert not p4['keep_action_schema_check']['accepted']
    assert 'proxy' in p4['label'].lower()


def test_activity_filter_is_not_progression():
    from pathlib import Path
    saved = json.loads(Path('outputs/cookie_cats_check.json').read_text())
    subset = saved['dataset']['cohorts']['activity_30_plus']
    assert subset['ci95'] == pytest.approx([-0.019388856, 0.001916601], abs=1e-8)
    assert '14 days' in saved['proposals'][0]['agent_flaw']
