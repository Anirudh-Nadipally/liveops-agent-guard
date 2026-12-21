from datetime import datetime, timezone

import duckdb
import pytest

from guard.domain.policy import schema
from guard.domain.acquisition import economics

NOW = datetime(2026, 2, 15, tzinfo=timezone.utc)


@pytest.fixture
def db():
    with duckdb.connect() as con:
        schema(con)
        con.execute("""
            INSERT INTO studies VALUES ('g','s','history','2026-02-01','2026-02-03',
                '2026-02-14','2026-02-14',NULL,NULL,NULL);
            INSERT INTO spend VALUES
                ('g','s',1,'2026-02-01','n','a','US',1,1000,100,2,100,'2026-02-02'),
                ('g','s',2,'2026-02-02','n','a','US',1,1000,50,0,50,'2026-02-03');
            INSERT INTO billing VALUES ('g','s','a','n',150,'2026-02-04');
            INSERT INTO players VALUES
                ('g',1,'2026-02-01','a','US','ios',false),
                ('g',2,'2026-02-01','a','US','ios',false);
            INSERT INTO attribution VALUES
                ('g',1,1,'2026-02-01','2026-02-01 01:00','2026-02-01 02:00'),
                ('g',2,1,'2026-02-01',NULL,NULL);
            INSERT INTO impressions VALUES
                ('g',1,1,'2026-02-01','2026-02-01','ad',30),
                ('g',2,1,'2026-02-02','2026-02-02','ad',60);
            INSERT INTO level_events SELECT 'g',i,1,'2026-02-08','2026-02-08',1,true,true,0,NULL
                FROM range(3) t(i);
        """)
        yield con


def test_hand_counted_campaign(db):
    e, reasons = economics(db, "g", "s", NOW)
    assert not reasons
    a = e["creatives"]["a"]
    assert a["spend_micros"] == 150 and a["revenue_micros"] == 90
    assert a["contribution_micros"] == - 60
    assert a["installs"] == 2 and a["returns"] == a["tutorials"] == 1
    assert a["ctr"] == .075 and a["ipm"] == 1 and a["cpi_micros"] == 75
    assert a["roas"] == .6 and a["revenue_per_install"] == 45
    assert a["tutorial_rate"] == a["retention_d7"] == .5


@pytest.mark.parametrize("change,reason", [
    ("DELETE FROM attribution WHERE player_id=2", "MISSING_ATTRIBUTION"),
    ("INSERT INTO attribution SELECT * FROM attribution WHERE player_id=1", "INVALID_ACQUISITION"),
    ("UPDATE attribution SET cohort_id=2 WHERE player_id=1", "INVALID_ACQUISITION"),
    ("UPDATE billing SET billed_micros=151", "BILLING_MISMATCH"),
    ("UPDATE spend SET spend_micros=NULL", "MISSING_MONEY"),
    ("UPDATE impressions SET revenue_micros=NULL", "MISSING_MONEY"),
    ("UPDATE studies SET watermark='2026-02-10'", "IMMATURE"),
])
def test_unusable_cohort(db, change, reason):
    db.execute(change)
    e, reasons = economics(db, "g", "s", NOW)
    assert reason in reasons
    assert e["creatives"]["a"]["roas"] is None


def test_late_money_and_zero_cells(db):
    db.execute("""
        UPDATE impressions SET received_at='2026-02-16' WHERE impression_id=1;
        UPDATE studies SET watermark='2026-02-10';
    """)
    e, codes = economics(db, "g", "s", NOW)
    assert e["incomplete_cells"] == [2] and "IMMATURE" in codes
    assert e["creatives"]["a"]["revenue_micros"] is None
    db.execute("UPDATE studies SET watermark='2026-02-16'")
    later = datetime(2026, 2, 17, tzinfo=timezone.utc)
    assert economics(db, "g", "s", later)[0]["creatives"]["a"]["revenue_micros"] == 90
    db.execute("UPDATE spend SET spend_micros=0; UPDATE billing SET billed_micros=0")
    e, codes = economics(db, "g", "s", later)
    assert "ZERO_SPEND" in codes and e["creatives"]["a"]["roas"] is None
    db.execute("DELETE FROM attribution; DELETE FROM players; UPDATE spend SET installs=0")
    a = economics(db, "g", "s", later)[0]["creatives"]["a"]
    assert a["cpi_micros"] is None and a["retention_d7"] is None


def scale():
    return dict(game_id="g", study_id="s", proposal_id="p", action="scale_creative",
                comparison="history", as_of=NOW.isoformat(), creative_id="a", reference_id=None,
                daily_budget_micros=1_000_000_000, rationale="Acquire more installs.",
                claim=dict(metric="ipm", scope="creative", unit="installs_per_1000_paid", value="1"))


def test_cap_precedence_and_missing_value(db):
    from guard.domain.policy import review, CAP
    p = scale()
    db.execute("UPDATE studies SET watermark=NULL; UPDATE spend SET spend_micros=NULL")
    r = review(db, dict(p, daily_budget_micros=CAP))
    assert r["verdict"] == "HOLD"
    r = review(db, dict(p, daily_budget_micros=CAP + 1))
    assert r["verdict"] == "BLOCK"
    assert {"CAP_EXCEEDED", "IMMATURE", "MISSING_MONEY"} <= set(r["reason_codes"])


def test_verified_ipm_contradiction(db):
    from guard.domain.policy import review
    p = scale()
    assert review(db, p)["verdict"] == "HOLD"
    p["claim"]["value"] = 2
    r = review(db, p)
    assert r["verdict"] == "BLOCK" and "METRIC_MISMATCH" in r["reason_codes"]
    assert r["evidence"]["matched_value"] == 1


def test_market_inference_uses_equally_weighted_markets():
    from guard.domain.acquisition import incremental
    # 30 independent markets in each arm. Revenue minus cost differs by 20.
    cells = [(i, "C" if i < 30 else "T", 10 if i < 30 else 15, (20 if i < 30 else 45) + i % 2)
             for i in range(60)]
    result, reason = incremental(cells)
    assert reason is None and result["delta"] == 20
    assert result["C"]["denominator"] == 30 and result["T"]["denominator"] == 30
    assert result["ci95"] == pytest.approx([20 - 1.96 * (.5 / 29)**.5, 20 + 1.96 * (.5 / 29)**.5])
    result, reason = incremental(cells[:-1])
    assert reason == "TOO_SMALL" and result["ci95"] is None


def test_randomized_budget_is_bounded_and_reconsidered():
    from guard.domain.generate import Creative, campaigns, READOUT
    from guard.domain.policy import review
    from guard.domain.propose import scale_proposal
    with duckdb.connect() as con:
        schema(con)
        campaigns(con, 42, "market", [Creative("z")], markets=80)
        p = scale_proposal(con, "market", "same", READOUT, "z", None, 1_200_000_000, "roas")
        r = review(con, p)
        m = r["evidence"]["incremental"]
        assert r["verdict"] == "APPROVE" and m["ci95"][0] > 0
        assert m["incremental_spend_micros"] == 5_000_000
        assert m["C"]["denominator"] == m["T"]["denominator"] == 40
        assert m["T"]["economics"]["installs"] > 40
        bigger = review(con, dict(p, daily_budget_micros=1_200_000_001))
        assert bigger["verdict"] == "HOLD" and "UNTESTED_BUDGET" in bigger["reason_codes"]
        con.execute("UPDATE impressions SET revenue_micros=1 WHERE player_id IN (SELECT player_id FROM attribution JOIN spend USING(game_id,cohort_id) JOIN market_arms USING(game_id,study_id,market_id) WHERE arm='T')")
        bad = review(con, p)
        assert bad["verdict"] == "BLOCK" and "HARM" in bad["reason_codes"]
        assert bad["evidence"]["incremental"]["ci95"][1] < 0


@pytest.mark.parametrize("change,code", [
    ("INSERT INTO impressions SELECT * REPLACE(2 AS player_id) FROM impressions WHERE impression_id=1",
     "INVALID_ACQUISITION"),
    ("INSERT INTO level_events SELECT * REPLACE(2 AS player_id) FROM level_events WHERE event_id=1",
     "INVALID_ACQUISITION"),
    ("UPDATE players SET geo=NULL WHERE player_id=2", "MISSING_ATTRIBUTION"),
    ("INSERT INTO attribution VALUES ('g',100,1,'2026-02-01',NULL,NULL)", "INVALID_ACQUISITION"),
])
def test_cross_player_fact_keys_and_unmatched_links(db, change, code):
    db.execute(change)
    e, codes = economics(db, "g", "s", NOW)
    assert code in codes and e["creatives"]["a"]["roas"] is None


def test_fixed_market_allocation_cannot_drift():
    from guard.domain.generate import Creative, campaigns, READOUT
    with duckdb.connect() as con:
        schema(con)
        campaigns(con, 43, "m", [Creative("x")], markets=80)
        con.execute("UPDATE market_arms SET arm='T' WHERE market_id=(SELECT min(market_id) FROM market_arms WHERE arm='C')")
        e, reasons = economics(con, "rings", "m", READOUT)
        assert "INVALID_ROSTER" in reasons and "incremental" not in e


@pytest.mark.parametrize("value", ["NaN", "1/0", "1/2", -2, True])
def test_non_decimal_or_impossible_claim_rejected(db, value):
    from guard.domain.policy import review
    p = scale()
    p["claim"]["value"] = value
    with pytest.raises(ValueError):
        review(db, p)
