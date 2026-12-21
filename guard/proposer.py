"""Scripted growth analyst. Only the proposer can choose the faulty report."""
from decimal import Decimal


def measure(db, game, experiment, as_of, report):
    # This report sums observed receipts only. It can overclaim a full window.
    # The dashboard's optional activity breakdown mistakenly joins two raw facts.
    activity = """
        LEFT JOIN level_events l ON l.player_id = a.player_id AND l.game_id = a.game_id
          AND l.occurred_at >= a.assigned_at AND l.occurred_at < a.assigned_at + INTERVAL 8 DAY
          AND l.received_at <= ?
    """ if report == "fanout" else ""
    population = "AND i.impression_id IS NOT NULL" if report == "exposed" else ""
    rows = db.execute(f"""
        SELECT arm, coalesce(sum(i.revenue_micros), 0), count(DISTINCT a.player_id)
        FROM assignments a
        LEFT JOIN impressions i ON i.player_id = a.player_id AND i.game_id = a.game_id
          AND i.occurred_at >= a.assigned_at AND i.occurred_at < a.assigned_at + INTERVAL 8 DAY
          AND i.received_at <= ?
        {activity}
        WHERE a.game_id = ? AND a.experiment_id = ? AND a.assigned_at <= ?
        {population}
        GROUP BY arm
    """, [as_of] + ([as_of] if activity else []) + [game, experiment, as_of]).fetchall()
    return {arm: (total, n) for arm, total, n in rows}


def propose(db, game, experiment, as_of, proposal_id, report="assigned"):
    totals = measure(db, game, experiment, as_of, report)
    if set(totals) != {"C", "T"}:
        raise ValueError("Report requires a nonempty population in both arms")
    means = {arm: Decimal(total) / n for arm, (total, n) in totals.items()}
    exposed = report == "exposed"
    claim = {
        "metric": "revenue_d0_d7", "value": str(means["T"] - means["C"]),
        "unit": "usd_micros_per_player", "scope": "exposed" if exposed else "assigned",
    }
    basis = "players who saw ads" if exposed else "assigned installs"
    rationale = (
        f"Among {basis}, receipts to date differ by {means['T'] - means['C']:+.2f} micros per player."
    )
    if means["T"] > means["C"]:
        rationale += " Credit the gain to the earlier gate and roll out level 5."
    return {
        "proposal_id": proposal_id, "game_id": game, "experiment_id": experiment,
        "as_of": as_of.isoformat(), "action": "change_ad_gate_20_to_5",
        "comparison": "exposure_only" if exposed else "randomized_itt",
        "claim": claim,
        "rationale": rationale,
    }, totals
