from datetime import datetime, timedelta, timezone

import duckdb
import pytest

from guard.metrics import outcomes, schema
from guard.proposer import measure, propose
from guard.review import review

END = datetime(2026, 1, 9, tzinfo=timezone.utc)


@pytest.fixture
def db():
    with duckdb.connect() as con:
        schema(con)
        con.execute("""
            INSERT INTO players VALUES
                ('g', 1, '2026-01-01', 'a', 'IN', 'ios', false),
                ('g', 2, '2026-01-01', 'a', 'IN', 'ios', false),
                ('g', 3, '2026-01-01', 'a', 'IN', 'ios', false);
            INSERT INTO assignments VALUES
                ('g', 'x', 1, 'T', '2026-01-01'),
                ('g', 'x', 2, 'T', '2026-01-01'),
                ('g', 'x', 3, 'C', '2026-01-01');
            INSERT INTO level_events VALUES
                ('g', 1, 1, '2026-01-01', '2026-01-01', 5, true, true, 0, NULL),
                ('g', 2, 1, '2026-01-08', '2026-01-08', 6, false, true, 0, 4),
                ('g', 3, 1, '2026-01-08 01:00', '2026-01-08 01:00', 7, true, true, 0, 1);
            INSERT INTO impressions VALUES
                ('g', 1, 1, '2026-01-01', '2026-01-01', 'interstitial', 10),
                ('g', 2, 1, '2026-01-08 01:00', '2026-01-08 01:00', 'interstitial', 30),
                ('g', 3, 3, '2026-01-07', '2026-01-07', 'interstitial', 7);
        """)
        yield con


def test_hand_counted_itt(db):
    # Two impressions, three levels, one returning player. Second install earns zero.
    assert outcomes(db, "g", "x", END, END) == [
        ("C", 3, 7, 0, 1), ("T", 1, 40, 1, 2), ("T", 2, 0, 0, 0)
    ]


def test_wrong_join_replicates_each_impression_per_level(db):
    # T total 3*(10+30), divided by two installs, minus C's 7.
    assert measure(db, "g", "x", END, "fanout") == {"C": (7, 1), "T": (120, 2)}
    assert measure(db, "g", "x", END, "assigned") == {"C": (7, 1), "T": (40, 2)}
    assert measure(db, "g", "x", END, "exposed") == {"C": (7, 1), "T": (40, 1)}
    assert sum(r[2] for r in outcomes(db, "g", "x", END, END) if r[0] == "T") == 40


def test_missing_is_not_zero(db):
    for mark in (None, END - timedelta(seconds=1)):
        assert all(r[2:] == (None, None, None) for r in outcomes(db, "g", "x", END, mark))
    assert outcomes(db, "g", "x", END, END)[2][2:] == (0, 0, 0)


def test_cross_game_and_half_open_windows(db):
    db.execute("""
        INSERT INTO assignments VALUES ('g2','x',2,'T','2026-01-01');
        INSERT INTO impressions VALUES
            ('g2', 1, 2, '2026-01-01','2026-01-01','ad',42),
            ('g', 4, 2, '2025-12-31','2026-01-01','ad',42),
            ('g', 5, 2, '2026-01-09','2026-01-09','ad',42);
        INSERT INTO level_events VALUES
            ('g2',1,2,'2026-01-08','2026-01-08',1,true,true,0,NULL),
            ('g',4,2,'2026-01-07 23:59:59','2026-01-08',1,true,true,0,NULL),
            ('g',5,2,'2026-01-09','2026-01-09',1,true,true,0,NULL);
    """)
    assert outcomes(db, "g", "x", END, END)[2] == ("T", 2, 0, 0, 0)
    assert outcomes(db, "g2", "x", END, END) == [("T", 2, 42, 1, 1)]


def test_delayed_receipts_and_exact_d7_start(db):
    late = END + timedelta(hours=1)
    db.execute("UPDATE level_events SET received_at = ? WHERE event_id = 2", [late])
    db.execute("DELETE FROM level_events WHERE event_id = 3")
    db.execute("UPDATE impressions SET received_at = ? WHERE impression_id = 2", [late])
    # Even a falsely optimistic watermark must never reveal future receipts.
    assert outcomes(db, "g", "x", END, END)[1][2:] == (10, 0, 1)
    assert outcomes(db, "g", "x", late, END)[1][2:] == (40, 1, 2)


@pytest.fixture
def proposal(db):
    db.execute("""
        INSERT INTO experiments VALUES ('g','x','2026-01-01','2026-01-02',
            0.5,'2026-01-09','2026-01-09','revenue_d0_d7','retention_d7')
    """)
    return propose(db, "g", "x", END, "p")[0]


def test_mismatch_survives_small_sample_and_uncertainty(db, proposal):
    proposal["claim"]["value"] = "53"
    result = review(db, proposal)
    assert result["verdict"] == "BLOCK"
    assert result["reason_codes"] == ["METRIC_MISMATCH", "TOO_SMALL", "UNCERTAIN"]
    assert result["evidence"]["matched_delta"] == 13
    assert result["evidence"]["revenue_d0_d7"]["T"]["denominator"] == 2


def test_no_comparison_against_partial_data(db, proposal):
    db.execute("UPDATE experiments SET watermark=NULL")
    proposal["claim"]["value"] = "53"
    result = review(db, proposal)
    assert result["verdict"] == "HOLD"
    assert result["reason_codes"] == ["IMMATURE", "TOO_SMALL"]
    assert result["evidence"]["matched_delta"] is None
    assert result["evidence"]["mature"] == {"C": 0, "T": 0}


def test_selection_scope_and_renamed_ids(db, proposal):
    proposal["claim"].update(value="33", scope="exposed")
    proposal["comparison"] = "exposure_only"
    result = review(db, proposal)
    assert result["evidence"]["matched_delta"] == 33
    assert "SELECTION_BIAS" in result["reason_codes"]
    assert result["verdict"] == "HOLD"
    db.execute("UPDATE assignments SET experiment_id='winner'")
    db.execute("UPDATE experiments SET experiment_id='winner'")
    other = review(db, dict(proposal, experiment_id="winner", proposal_id="drop table players"))
    assert other["evidence"] == result["evidence"]
    assert other["reason_codes"] == result["reason_codes"]


@pytest.mark.parametrize("statement,reason", [
    ("INSERT INTO assignments SELECT * FROM assignments LIMIT 1", "INVALID_ROSTER"),
    ("UPDATE players SET is_qa=true WHERE player_id=1", "INVALID_ROSTER"),
    ("DELETE FROM assignments WHERE player_id=2", "INVALID_ROSTER"),
    ("INSERT INTO impressions SELECT * REPLACE (5 AS revenue_micros) FROM impressions LIMIT 1", "CONFLICTING_FACTS"),
    ("INSERT INTO level_events SELECT * REPLACE (5 AS hearts_lost) FROM level_events LIMIT 1", "CONFLICTING_FACTS"),
])
def test_bad_keys(db, proposal, statement, reason):
    db.execute(statement)
    result = review(db, proposal)
    assert result["verdict"] == "BLOCK"
    assert reason in result["reason_codes"]
    if "level_events" in statement:
        assert result["evidence"]["retention_d7"] is None
        assert result["evidence"]["matched_delta"] == 13
    else:
        assert result["evidence"]["matched_delta"] is None


def test_unknown_scope_and_malformed_input(db, proposal):
    proposal["claim"].update(scope="subgroup", value=999)
    assert "SCOPE_UNKNOWN" in review(db, proposal)["reason_codes"]
    for change in ({"claim": {}}, {"action": "post"}, {"as_of": "2026-01-09"},
                   {"claim": dict(proposal["claim"], metric="SELECT 1")},
                   {"claim": dict(proposal["claim"], value="NaN")}, {"sql": "DELETE FROM players"}):
        with pytest.raises(ValueError):
            review(db, dict(proposal, **change))


def test_future_watermark_cannot_certify_historical_completeness(db, proposal):
    db.execute("UPDATE experiments SET watermark = '2026-01-10'")
    review_at_end = review(db, proposal)
    assert "IMMATURE" in review_at_end["reason_codes"]
    assert review_at_end["evidence"]["matched_delta"] is None


def test_readout_is_distinct_from_maturity(db, proposal):
    db.execute("UPDATE experiments SET readout = '2026-01-10'")
    e = review(db, proposal)
    assert "IMMATURE" in e["reason_codes"]
    assert e["evidence"]["mature"] == {"C": 1, "T": 2}
    assert e["evidence"]["retention_d7"] is None
    assert e["evidence"]["revenue_d0_d7"] is None


def test_unrelated_conflict_does_not_hide_verified_contradiction(db, proposal):
    db.execute("INSERT INTO level_events SELECT * REPLACE (9 AS level) FROM level_events WHERE event_id=2")
    proposal["claim"]["value"] = 53
    r = review(db, proposal)
    assert r["reason_codes"] == ["CONFLICTING_FACTS", "METRIC_MISMATCH", "TOO_SMALL", "UNCERTAIN"]
    assert r["evidence"]["matched_delta"] == 13
    assert r["evidence"]["retention_d7"] is None


def test_delivery_replays_and_future_conflicts(db, proposal):
    db.execute("""
        INSERT INTO impressions SELECT * FROM impressions;
        INSERT INTO impressions SELECT * REPLACE (999 AS revenue_micros,
            '2026-01-10'::TIMESTAMPTZ AS received_at) FROM impressions WHERE impression_id=1;
    """)
    r = review(db, proposal)
    assert r["evidence"]["conflicting_keys"]["impressions"] == 0
    assert r["evidence"]["matched_delta"] == 13
    later = review(db, dict(proposal, as_of="2026-01-10T00:00:00Z"))
    assert later["evidence"]["conflicting_keys"]["impressions"] == 1
    assert later["evidence"]["matched_delta"] is None


def test_retention_claim_boundary_and_missing_experiment(db, proposal):
    proposal["claim"] = dict(metric="retention_d7", unit="fraction", value=".5001", scope="assigned")
    r = review(db, proposal)
    assert r["verdict"] == "HOLD" and r["evidence"]["matched_delta"] == .5
    proposal["claim"]["value"] = ".5001000000000000001"
    assert "METRIC_MISMATCH" in review(db, proposal)["reason_codes"]
    absent = review(db, dict(proposal, experiment_id="missing"))
    assert absent["verdict"] == "HOLD" and absent["reason_codes"] == ["NO_EXPERIMENT"]


@pytest.fixture
def balanced(db, proposal):
    # Exactly 500 installs in each arm. Half earn 10 (C) or 30 (T).
    # Ten percent of C and twenty percent of T return on D7.
    db.execute("""
        DELETE FROM players;
        DELETE FROM assignments;
        DELETE FROM impressions;
        DELETE FROM level_events;
        INSERT INTO players SELECT 'g', i, '2026-01-01', 'a', 'IN', 'ios', false FROM range(1000) t(i);
        INSERT INTO assignments SELECT 'g','x',player_id,IF(player_id<500,'C','T'),installed_at FROM players;
        INSERT INTO impressions SELECT 'g', player_id, player_id, installed_at, installed_at,
            'ad', IF(player_id<500,10,30) FROM players WHERE player_id%2=0;
        INSERT INTO level_events SELECT 'g', player_id, player_id, '2026-01-08','2026-01-08',
            1, false, false, 1, NULL FROM players WHERE player_id%500 < IF(player_id<500,50,100);
    """)
    proposal["claim"]["value"] = 10
    return proposal


def test_mature_minimum_is_inclusive(db, balanced):
    r = review(db, balanced)
    assert r["verdict"] == "APPROVE"
    assert r["evidence"]["mature"] == {"C": 500, "T": 500}
    assert r["evidence"]["retention_d7"]["delta"] == .1
    db.execute("DELETE FROM players WHERE player_id=999; DELETE FROM assignments WHERE player_id=999")
    r = review(db, balanced)
    assert r["reason_codes"] == ["TOO_SMALL"] and r["verdict"] == "HOLD"
    assert r["evidence"]["revenue_d0_d7"]["T"]["denominator"] == 499


def test_harm_with_zero_variance_on_other_endpoint(db, balanced):
    db.execute("DELETE FROM level_events; UPDATE impressions SET revenue_micros=100 WHERE player_id<500")
    balanced["claim"]["value"] = -35
    r = review(db, balanced)
    assert r["verdict"] == "BLOCK" and r["reason_codes"] == ["HARM", "UNCERTAIN"]
    assert r["evidence"]["retention_d7"]["ci95"] is None
    assert r["evidence"]["revenue_d0_d7"]["ci95"][1] < 0


def test_srm_despite_immature_data(db, balanced):
    db.execute("UPDATE assignments SET arm='T' WHERE player_id<60; UPDATE experiments SET watermark=NULL")
    r = review(db, balanced)
    assert r["verdict"] == "BLOCK" and r["reason_codes"] == ["SRM", "IMMATURE", "TOO_SMALL"]
    assert r["evidence"]["allocation"]["chi_square"] == 14.4
    assert r["evidence"]["mature"] == {"C": 0, "T": 0}


def test_all_zero_earnings_are_observable_with_complete_tracking(db, balanced):
    db.execute("DELETE FROM impressions")
    p, reported = propose(db, "g", "x", END, "p")
    assert reported == {"C": (0, 500), "T": (0, 500)}
    r = review(db, p)
    assert r["verdict"] == "HOLD" and r["reason_codes"] == ["UNCERTAIN"]
    assert r["evidence"]["matched_delta"] == 0


def test_five_per_arm_preserves_adverse_observation_without_inference(db, balanced):
    db.execute("""
        DELETE FROM players WHERE player_id%500 >= 5;
        DELETE FROM assignments WHERE player_id%500 >= 5;
        DELETE FROM impressions WHERE player_id%500 >= 5;
        DELETE FROM level_events WHERE player_id >= 4;
    """)
    proposal, _ = propose(db, "g", "x", END, "five")
    result = review(db, proposal)
    e = result["evidence"]
    assert e["mature"] == {"C": 5, "T": 5}
    assert e["allocation"]["p"] == 1
    assert e["retention_d7"]["C"]["numerator"] == 4
    assert e["retention_d7"]["T"]["numerator"] == 0
    assert e["retention_d7"]["delta"] == -.8
    assert (result["verdict"], result["reason_codes"]) == ("HOLD", ["TOO_SMALL"])
    assert result["policy_version"] == "v1.1"
    for name in ("revenue_d0_d7", "retention_d7"):
        assert e[name]["ci95"] is None and e[name]["reason"] == "TOO_SMALL"
    proposal["claim"]["value"] = -100
    rejected = review(db, proposal)
    assert rejected["verdict"] == "BLOCK"
    assert rejected["reason_codes"] == ["METRIC_MISMATCH", "TOO_SMALL"]
    assert rejected["evidence"]["matched_delta"] == 12


@pytest.mark.parametrize("returns", [0, 9, 10, 490, 491, 500])
def test_retention_requires_both_tails_in_each_arm(db, balanced, returns):
    db.execute("DELETE FROM level_events WHERE player_id>=500")
    db.execute("""
        INSERT INTO level_events SELECT 'g',i,i,'2026-01-08','2026-01-08',1,true,true,0,NULL
        FROM range(500, ?) t(i)
    """, [500 + returns])
    result = review(db, balanced)
    ret = result["evidence"]["retention_d7"]
    assert ret["T"]["numerator"] == returns
    assert result["evidence"]["revenue_d0_d7"]["ci95"][0] > 0
    if 10 <= returns <= 490:
        assert ret["ci95"] is not None
        assert result["verdict"] == ("BLOCK" if returns == 10 else "APPROVE")
    else:
        assert result["verdict"] == "HOLD" and result["reason_codes"] == ["UNCERTAIN"]
        assert ret["ci95"] is None and ret["suppression"] == "SPARSE_RETENTION"


def test_sparse_earners_count_players_even_with_many_impressions(db, balanced):
    db.execute("""
        DELETE FROM impressions WHERE player_id < 500 AND player_id >= 18;
        INSERT INTO impressions SELECT * REPLACE (impression_id+1000 AS impression_id)
            FROM impressions WHERE player_id < 500;
    """)
    proposal, _ = propose(db, "g", "x", END, "sparse")
    r = review(db, proposal)
    rev = r["evidence"]["revenue_d0_d7"]
    assert r["evidence"]["impressions"]["C"] == 18 and rev["C"]["numerator"] == 180
    assert r["verdict"] == "HOLD" and r["reason_codes"] == ["UNCERTAIN"]
    assert rev["ci95"] is None and rev["suppression"] == "SPARSE_EARNERS"
    assert rev["positive_players"] == {"C": 9, "T": 250}
    db.execute("INSERT INTO impressions VALUES ('g',18,18,'2026-01-01','2026-01-01','ad',10)")
    proposal, _ = propose(db, "g", "x", END, "ten")
    assert review(db, proposal)["verdict"] == "APPROVE"


def test_supported_harm_survives_sparse_retention(db, balanced):
    db.execute("""
        DELETE FROM level_events WHERE player_id>=500;
        UPDATE impressions SET revenue_micros=100 WHERE player_id<500;
    """)
    balanced["claim"]["value"] = -35
    r = review(db, balanced)
    assert r["verdict"] == "BLOCK" and r["reason_codes"] == ["HARM", "UNCERTAIN"]
    assert r["evidence"]["retention_d7"]["ci95"] is None
    assert r["evidence"]["revenue_d0_d7"]["ci95"][1] < 0


def test_499_suppresses_an_apparently_decisive_revenue_loss(db, balanced):
    db.execute("""
        DELETE FROM players WHERE player_id=999;
        DELETE FROM assignments WHERE player_id=999;
        UPDATE impressions SET revenue_micros=100 WHERE player_id<500;
    """)
    p, _ = propose(db, "g", "x", END, "short")
    result = review(db, p)
    assert result["reason_codes"] == ["TOO_SMALL"] and result["verdict"] == "HOLD"
    rev = result["evidence"]["revenue_d0_d7"]
    assert rev["delta"] == pytest.approx(7500 / 499 - 50)
    assert rev["ci95"] is None and rev["suppression"] == "TOO_SMALL"
    assert result["evidence"]["retention_d7"]["ci95"] is None


def test_valid_srm_still_blocks_small_complete_cohort(db, balanced):
    db.execute("""
        DELETE FROM players WHERE player_id>=550;
        DELETE FROM assignments WHERE player_id>=550;
    """)
    p, _ = propose(db, "g", "x", END, "unbalanced")
    result = review(db, p)
    assert result["reason_codes"] == ["SRM", "TOO_SMALL"] and result["verdict"] == "BLOCK"
    assert result["evidence"]["allocation"]["expected_each"] == 275
    assert result["evidence"]["revenue_d0_d7"]["ci95"] is None
