from datetime import datetime, timezone

import duckdb
import pytest

from guard.domain.policy import schema, review
from guard.domain.ring import delivery

NOW = datetime(2026, 2, 15, tzinfo=timezone.utc)


@pytest.fixture
def db():
    with duckdb.connect() as con:
        schema(con)
        con.execute("""
            INSERT INTO studies VALUES ('g','s','delivery','2026-02-01','2026-02-02',
                '2026-02-14','2026-02-14',NULL,NULL,NULL);
            INSERT INTO players SELECT 'g',i,'2026-02-01','a','IN','ios',false FROM range(1,4) t(i);
            INSERT INTO assignments SELECT 'g','s',player_id,'C',installed_at FROM players;
            INSERT INTO sessions VALUES
                ('g',1,1,'2026-02-01','2026-02-01',10,true,4),
                ('g',2,2,'2026-02-01','2026-02-01',25,false,1);
            INSERT INTO ad_slots SELECT 'g',i,IF(i=5,2,1),'2026-02-01','2026-02-01',
                true, i<=3, i<=2, i=1 FROM range(1,6) t(i);
            INSERT INTO impressions VALUES ('g',1,1,'2026-02-01','2026-02-01','rewarded',900);
        """)
        yield con


def test_hand_counted_funnel(db):
    e, codes = delivery(db, "g", "s", NOW)
    assert not codes
    assert (e["assigned"], e["minutes"], e["online_minutes"], e["offline_minutes"]) == (3, 35, 10, 25)
    assert e["online_sessions"] == e["offline_sessions"] == 1
    assert e["eligible"] == 4 and e["requests"] == 3 and e["fills"] == 2 and e["renders"] == 1
    assert e["request_rate"] == .75 and e["fill_rate"] == 2 / 3 and e["render_rate"] == .5
    assert e["revenue_per_install"] == 300 and e["revenue_per_opportunity"] == 225
    assert e["ecpm_micros"] == 900000


def test_all_offline_is_not_outage(db):
    db.execute("UPDATE sessions SET online=false; UPDATE ad_slots SET requested=false,filled=false,rendered=false; DELETE FROM impressions")
    e, _ = delivery(db, "g", "s", NOW)
    assert e["offline_minutes"] == 35 and e["revenue_per_install"] == 0
    assert e["eligible"] == 0 and e["request_rate"] is None
    assert e["fill_rate"] is None and e["ecpm_micros"] is None and e["revenue_per_opportunity"] is None
    assert not e["weak_stages"]


def test_missing_connectivity_and_late_slot(db):
    db.execute("UPDATE sessions SET online=NULL WHERE session_id=2")
    e, codes = delivery(db, "g", "s", NOW)
    assert e["unknown_minutes"] == 25 and "MISSING_CONNECTIVITY" in codes
    db.execute("UPDATE ad_slots SET received_at='2026-02-17' WHERE slot_id=4")
    e, codes = delivery(db, "g", "s", NOW)
    assert "MISSING_DELIVERY" in codes and e["request_rate"] is None


@pytest.mark.parametrize("stage", ["request", "fill", "render"])
def test_delivery_loss_is_stage_specific(stage):
    from guard.domain.generate import pipeline, READOUT
    from guard.domain.propose import delivery_proposal
    with duckdb.connect() as con:
        schema(con)
        pipeline(con, 42, "signal", **{stage:.2})
        p = delivery_proposal(con, "signal", "p", READOUT, True)
        result = review(con, p)
        assert result["evidence"]["weak_stages"] == [stage]
        assert result["verdict"] == ("APPROVE" if stage == "fill" else "HOLD")
        con.execute("UPDATE sessions SET online=NULL")
        missing = review(con, p)
        assert missing["verdict"] == "HOLD" and "MISSING_CONNECTIVITY" in missing["reason_codes"]
        assert missing["evidence"]["fill_rate"] is None


def test_hand_counted_interaction(db):
    from guard.domain.ring import interactions
    db.execute("""
        INSERT INTO taps VALUES
          ('g',1,1,'2026-02-01','2026-02-01',20,400,4,false,1,true,true),
          ('g',2,1,'2026-02-01','2026-02-01',20,400,6,false,1,true,false),
          ('g',3,1,'2026-02-01','2026-02-01',20,400,0,true,0,false,false),
          ('g',4,2,'2026-02-01','2026-02-01',20,800,6,false,1,false,false),
          ('g',5,2,'2026-02-01','2026-02-01',20,800,NULL,false,1,false,false);
        INSERT INTO level_events VALUES
          ('g',1,1,'2026-02-02','2026-02-02',2,true,false,0,NULL),
          ('g',2,2,'2026-02-03','2026-02-03',2,true,false,0,NULL);
    """)
    counts, players = interactions(db, "g", "s", NOW)
    a = counts["C"]
    assert len(players["C"]) == a["assigned"] == 3
    assert a["errors"] == 4 and a["error_rate"] == .8
    assert a["near"] == 2 and a["measured_errors"] == 3 and a["near_fraction"] == 2 / 3
    assert a["spatial_coverage"] == .75
    assert a["views"] == 1 and a["offers"] == 2 and a["conversion"] == .5
    assert a["steps"] == 1 and a["hearts"] == 4
    assert a["retries"] == 3
    assert a["subsequent"] == 1 and a["nonreturn_24_48"] == 2 / 3
    db.execute("UPDATE taps SET received_at='2026-02-16' WHERE tap_id=2")
    assert interactions(db, "g", "s", NOW)[0]["C"]["errors"] == 3


def test_randomized_guardrails_use_nonparticipants_too():
    from guard.domain.generate import boards, READOUT
    from guard.domain.propose import board_proposal
    with duckdb.connect() as con:
        schema(con)
        boards(con, 42, "trial", randomized=True)
        p = board_proposal(con, "trial", "opaque", READOUT, True)
        r = review(con, p)
        assert r["verdict"] == "APPROVE"
        e = r["evidence"]
        for k in "CT":
            assert e["groups"][k]["participants"] < e["roster"][k]
            for endpoint in ("completion_24h", "retention_d7", "revenue_d0_d7"):
                item = e[endpoint]
                assert item[k]["denominator"] == e["roster"][k]
                assert item["ci95"][0] > item["threshold"]
        con.execute("UPDATE taps SET distance_px=NULL")
        assert review(con, p)["verdict"] == "APPROVE"
        con.execute("UPDATE impressions SET revenue_micros=10 WHERE player_id IN (SELECT player_id FROM assignments WHERE arm='T')")
        bad = review(con, p)
        assert bad["verdict"] == "BLOCK" and "HARM" in bad["reason_codes"]


def test_late_render_receipt_does_not_become_zero_revenue(db):
    db.execute("UPDATE impressions SET received_at='2026-02-16'")
    e, codes = delivery(db, "g", "s", NOW)
    assert "MISSING_DELIVERY" in codes and e["revenue_per_install"] is None
    assert e["render_rate"] is None and e["observed_micros"] == 0
    later = datetime(2026, 2, 17, tzinfo=timezone.utc)
    assert delivery(db, "g", "s", later)[0]["revenue_per_install"] == 300


def test_immature_board_does_not_hide_allocation_failure():
    from guard.domain.generate import boards, READOUT
    from guard.domain.propose import board_proposal
    with duckdb.connect() as con:
        schema(con)
        boards(con, 42, "x", randomized=True, n=1000)
        con.execute("UPDATE assignments SET arm='T' WHERE player_id<300; UPDATE studies SET watermark=NULL")
        p = board_proposal(con, "x", "p", READOUT, True)
        result = review(con, p)
        assert result["verdict"] == "BLOCK"
        assert result["reason_codes"] == ["SRM", "IMMATURE"]
        assert result["evidence"]["allocation"]["p"] < .001


def test_changed_board_cannot_isolate_hitbox_effect():
    from guard.domain.generate import boards, READOUT
    from guard.domain.propose import board_proposal
    with duckdb.connect() as con:
        schema(con)
        boards(con, 43, "x", randomized=True)
        p = board_proposal(con, "x", "p", READOUT, True)
        con.execute("UPDATE taps SET density=12 WHERE player_id IN (SELECT player_id FROM assignments WHERE arm='C')")
        r = review(con, p)
        assert r["verdict"] == "HOLD" and "DESIGN_MISMATCH" in r["reason_codes"]
