from collections import defaultdict

import duckdb
import pytest

from guard.simulate import Settings, simulate


def history(**effects):
    """Compare the same players using only observable rows, in gameplay order."""
    with duckdb.connect() as db:
        simulate(db, 42, "pair", Settings(installs=3000, **effects))
        arms = dict(db.sql("SELECT player_id, arm FROM assignments").fetchall())
        play = defaultdict(list)
        for pid, level, online, micros in db.sql("""
            SELECT player_id, level, online, revenue_micros
            FROM level_events JOIN assignments USING (game_id, player_id)
            LEFT JOIN impressions USING (game_id, player_id, occurred_at)
            WHERE occurred_at < assigned_at + INTERVAL 168 HOUR
            ORDER BY player_id, level
        """).fetchall():
            play[pid].append((level, online, micros))
        return arms, play


def test_exit_only_after_served_early_ad():
    roster, neutral = history()
    arms, stop = history(early_exit=1)
    assert roster == arms
    truncated = skipped_offline = 0
    for pid in roster:
        prior = neutral[pid]
        first = next((level for level, _, amount in prior if level < 20 and amount), None)
        if first is None:
            assert stop[pid] == prior
            continue
        assert arms[pid] == "T"
        assert stop[pid] == prior[:first]  # Includes the triggering impression itself.
        truncated += len(prior) > first
        skipped_offline += first > 5
    assert truncated > 0 and skipped_offline > 0


def test_stochastic_exit_and_positive_extension_share_unchanged_prefixes():
    roster, neutral = history()
    _, exits = history(early_exit=.1)
    _, repeats = history(early_exit=.1)
    _, longer = history(early_extension=.3)
    assert exits == repeats
    shorter = extended = continued = 0
    for pid in roster:
        base = neutral[pid]
        assert exits[pid] == base[:len(exits[pid])]
        assert longer[pid][:len(base)] == base
        if len(exits[pid]) < len(base):
            level, online, revenue = exits[pid][-1]
            assert online and revenue and level in (5, 10, 15)
            shorter += 1
        if len(longer[pid]) > len(base):
            assert any(amount and level < 20 for level, _, amount in base)
            extended += 1
        if len(base) > 5 and base[4][2] and len(exits[pid]) > 5:
            continued += 1
    assert min(shorter, extended, continued) > 0


@pytest.mark.parametrize("params", [{"early_exit": -.1}, {"early_extension": 1.1},
                                    {"early_exit": .6, "early_extension": .6}])
def test_invalid_continuation_probabilities(params):
    with pytest.raises(ValueError):
        Settings(**params)


def test_paired_sensitivity_uses_assigned_and_exposed_denominators():
    from guard.sensitivity import sensitivity
    neutral, friction, severe = sensitivity(42)
    for row in (neutral, friction, severe):
        c, t = row["arms"]["C"], row["arms"]["T"]
        assert row["d0_delta"] > 0
        assert row["itt_delta"] == pytest.approx(t["micros"]/t["n"] - c["micros"]/c["n"])
        assert row["exposed_delta"] == pytest.approx(t["micros"]/t["exposed"] - c["micros"]/c["exposed"])
        assert row["d0_delta"] + row["later_delta"] == pytest.approx(row["itt_delta"])
        assert c == neutral["arms"]["C"]
        assert t["n"] == neutral["arms"]["T"]["n"]
    for field in ("pre_d7_levels", "impressions", "micros"):
        assert neutral["arms"]["T"][field] > friction["arms"]["T"][field] > severe["arms"]["T"][field]
    assert severe["exposed_delta"] < 0 < severe["itt_delta"]
    assert 0 < severe["itt_delta"] < severe["early_receipts_delta"]
    assert severe["retention_delta"] < -.01
    assert neutral["later_delta"] > friction["later_delta"] > severe["later_delta"]


def test_stress_contrasts_match_independent_recomputation():
    from guard.proposer import measure, propose
    from guard.review import review
    from guard.sensitivity import _summarize
    from guard.simulate import EARLY_LOOK, GAME, READOUT

    with duckdb.connect() as db:
        simulate(db, 43, "trial", Settings(early_exit=.5))
        arms = _summarize(db)
        early = measure(db, GAME, "trial", EARLY_LOOK, "assigned")
        p, _ = propose(db, GAME, "trial", READOUT, "independent", "exposed")
        r = review(db, p)
        e = r["evidence"]
        assert e["matched_delta"] < 0 < e["revenue_d0_d7"]["delta"]
        assert "SELECTION_BIAS" in r["reason_codes"] and "METRIC_MISMATCH" not in r["reason_codes"]
        for k, arm in arms.items():
            assert early[k] == (arm["early_receipts_micros"], arm["n"])
            assert e["matched_arms"][k]["denominator"] == arm["exposed"]
            assert e["revenue_d0_d7"][k]["numerator"] == arm["micros"]
            assert e["retention_d7"][k]["numerator"] == arm["returned"]
            assert e["impressions"][k] == arm["impressions"]
