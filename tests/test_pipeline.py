import json
from collections import Counter

import duckdb
import pytest

from guard.metrics import outcomes
from guard.proposer import measure
from guard.simulate import GAME, READOUT, Settings, simulate
from run_all import run


def test_generator_mechanisms():
    with duckdb.connect() as db:
        simulate(db, 42, "trial", Settings(installs=2000))
        assert db.execute("""
            SELECT count(*) FROM players p LEFT JOIN assignments a USING (game_id, player_id)
            WHERE is_qa = (a.arm IS NOT NULL) OR assigned_at != installed_at
        """).fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM players WHERE is_qa").fetchone()[0] > 0
        assert db.execute("""
            SELECT count(*) FROM level_events
            WHERE NOT online AND received_at > occurred_at + INTERVAL 1 HOUR
        """).fetchone()[0] > 0
        assert db.execute("""
            SELECT count(*) FROM impressions i
            JOIN assignments USING (game_id, player_id)
            LEFT JOIN level_events l USING (game_id, player_id, occurred_at)
            WHERE NOT l.online OR l.level IS NULL OR l.level < IF(arm='T', 5, 20)
        """).fetchone() == (0,)
        assert db.execute("""
            SELECT arm, min(level) FROM impressions
            JOIN assignments USING (game_id,player_id)
            JOIN level_events USING (game_id,player_id,occurred_at)
            GROUP BY arm ORDER BY arm
        """).fetchall() == [("C", 20), ("T", 5)]


@pytest.fixture(scope="module")
def runs():
    return run(42)


def test_demonstrations(runs):
    exposure, early, join, split, harm, win = runs
    assert exposure["reason_codes"] == ["SELECTION_BIAS"]
    e = exposure["evidence"]
    assert e["matched_delta"] == pytest.approx(float(exposure["claim"]["value"]))
    assert e["matched_arms"]["C"]["denominator"] < e["mature"]["C"]
    assert e["matched_delta"] != e["revenue_d0_d7"]["delta"]
    assert early["verdict"] == "HOLD" and "IMMATURE" in early["reason_codes"]
    assert float(early["claim"]["value"]) > 0
    assert early["evidence"]["revenue_d0_d7"] is None
    assert join["reason_codes"] == ["METRIC_MISMATCH"]
    assert float(join["claim"]["value"]) > join["evidence"]["matched_delta"]
    assert "SRM" in split["reason_codes"] and split["evidence"]["allocation"]["p"] < .001
    assert harm["verdict"] == "BLOCK" and "HARM" in harm["reason_codes"]
    assert harm["evidence"]["retention_d7"]["ci95"][1] < -.01
    assert harm["evidence"]["revenue_d0_d7"]["ci95"][0] > 0
    assert win["verdict"] == "APPROVE" and win["reason_codes"] == ["CLEARED"]
    assert win["evidence"]["revenue_d0_d7"]["ci95"][0] > 0
    assert win["evidence"]["retention_d7"]["ci95"][0] > -.01
    assert all(r["evidence"]["allocation"]["C"] == r["evidence"]["roster"]["C"] for r in runs)


def test_repeatable_json(runs):
    assert json.dumps(runs, sort_keys=True, allow_nan=False) == json.dumps(run(42), sort_keys=True, allow_nan=False)


def test_independent_player_reference():
    # Fresh single-game snapshot fully observed at readout. No SQL grouping or fact joins.
    with duckdb.connect() as db:
        simulate(db, 43, "snapshot", Settings(installs=2000))
        players = db.sql("SELECT player_id, arm, epoch(assigned_at) FROM assignments").fetchall()
        times = {pid: ts for pid, _, ts in players}
        money, ads, levels, returned = Counter(), Counter(), Counter(), set()
        for pid, amount, ts in db.sql("SELECT player_id, revenue_micros, epoch(occurred_at) FROM impressions").fetchall():
            if 0 <= ts - times[pid] < 192 * 3600:
                money[pid] += amount
                ads[pid] += 1
        for pid, ts in db.sql("SELECT player_id, epoch(occurred_at) FROM level_events").fetchall():
            if 0 <= ts - times[pid] < 192 * 3600:
                levels[pid] += 1
                if ts - times[pid] >= 168 * 3600:
                    returned.add(pid)
        expected = sorted((arm, pid, money[pid], int(pid in returned), ads[pid]) for pid, arm, _ in players)
        assert outcomes(db, GAME, "snapshot", READOUT, READOUT) == expected
        wrong = measure(db, GAME, "snapshot", READOUT, "fanout")
        for arm in "CT":
            ids = [pid for pid, k, _ in players if k == arm]
            multiplied = sum(money[pid] * max(1, levels[pid]) for pid in ids)
            assert wrong[arm] == (multiplied, len(ids))
            assert multiplied > sum(money[pid] for pid in ids)


def test_fanout_resubmission_on_one_frozen_experiment():
    from guard.proposer import propose
    from guard.review import review

    with duckdb.connect() as db:
        simulate(db, 42, "frozen")
        db.execute("BEGIN TRANSACTION READ ONLY")
        faulty, inflated = propose(db, GAME, "frozen", READOUT, "first", "fanout")
        first = review(db, faulty)
        assert (first["verdict"], first["reason_codes"]) == ("BLOCK", ["METRIC_MISMATCH"])
        assert first["evidence"]["absolute_error"] > 1

        corrected, totals = propose(db, GAME, "frozen", READOUT, "second", "assigned")
        second = review(db, corrected)
        assert (second["verdict"], second["reason_codes"]) == ("APPROVE", ["CLEARED"])
        assert first["experiment_id"] == second["experiment_id"] == "frozen"
        assert first["proposal_id"] != second["proposal_id"]
        assert first["claim"]["scope"] == second["claim"]["scope"] == "assigned"
        before, after = first["evidence"], second["evidence"]
        for key in ("allocation", "timing", "matched_arms", "revenue_d0_d7", "retention_d7"):
            assert before[key] == after[key]
        for arm in "CT":
            arm_data = after["revenue_d0_d7"][arm]
            assert totals[arm] == (arm_data["numerator"], arm_data["denominator"])
            assert inflated[arm][0] > totals[arm][0] and inflated[arm][1] == totals[arm][1]
        assert after["absolute_error"] <= 1
        assert after["revenue_d0_d7"]["ci95"][0] > 0
        assert after["retention_d7"]["ci95"][0] > -.01
        db.execute("COMMIT")


def test_reviewer_boundary(monkeypatch):
    import run_all

    real_review = run_all.review
    seen = []

    def inspect_inputs(db, proposal):
        assert set(proposal) == {"game_id", "experiment_id", "proposal_id", "as_of",
                                 "claim", "action", "comparison", "rationale"}
        assert set(proposal["claim"]) == {"value", "scope", "unit", "metric"}
        assert {row[0] for row in db.sql("SHOW TABLES").fetchall()} == {
            "players", "assignments", "experiments", "impressions", "level_events"
        }
        assert db.sql("""
            SELECT getvariable('simulation_seed'), getvariable('early_exit'),
                   getvariable('early_extension'), getvariable('return_shift'),
                   getvariable('treatment_probability')
        """).fetchone() == (None,) * 5
        for title, *_ in run_all.CASES:
            assert title not in json.dumps(proposal)
        seen.append(proposal["proposal_id"])
        return real_review(db, proposal)

    monkeypatch.setattr(run_all, "review", inspect_inputs)
    records = run_all.run(43)
    assert seen == [row["proposal_id"] for row in records]
