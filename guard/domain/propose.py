"""Scripted analyst reports. All claims use independently queried received facts."""
from decimal import Decimal


def proposal(key, pid, now, design, action, rationale, metric, scope, unit, numerator, denominator):
    return dict(proposal_id=pid, game_id="rings", study_id=key, as_of=now.isoformat(),
                action=action, comparison=design, rationale=rationale,
                claim=dict(metric=metric, scope=scope, unit=unit, value=str(Decimal(numerator) / denominator)))


def scale_proposal(db, key, pid, now, creative, reference, budget, metric):
    design = db.execute("SELECT design FROM studies WHERE game_id='rings' AND study_id=?", [key]).fetchone()[0]
    paid, installs, cost = db.execute("""
        SELECT sum(paid_impressions),sum(installs),sum(spend_micros) FROM spend
        WHERE game_id='rings' AND study_id=? AND creative_id=? AND received_at<=?
    """, [key, creative, now]).fetchone()
    if metric == "ipm":
        report = ("ipm", "creative", "installs_per_1000_paid", 1000 * installs, paid)
        why = f"Scale for volume. The network reports {installs} installs for {cost} micros."
    else:
        money = db.execute("""
            SELECT sum(revenue_micros) FROM players JOIN impressions USING(game_id,player_id)
            WHERE game_id='rings' AND creative_id=? AND received_at<=?
              AND occurred_at >= installed_at AND occurred_at < installed_at+INTERVAL 192 HOUR
        """, [creative, now]).fetchone()[0]
        report = ("roas", "creative", "revenue_per_spend", money, cost)
        why = f"Scale on observed revenue of {money} micros against {cost} micros of media."
    p = proposal(key, pid, now, design, "scale_creative", why, *report)
    return dict(**p, creative_id=creative, reference_id=reference, daily_budget_micros=budget)


def delivery_proposal(db, key, pid, now, investigate=False):
    if investigate:
        fills, requests = db.execute("""
            SELECT count(*) FILTER(filled),count(*) FILTER(requested)
            FROM ad_slots WHERE game_id='rings' AND received_at<=?
        """, [now]).fetchone()
        return proposal(key, pid, now, "delivery", "investigate_fill",
                        f"Only {fills} fills from {requests} requests. Inspect inventory.",
                        "fill_rate", "requests", "fraction", fills, requests)
    money, n = db.execute("""
        SELECT coalesce(sum(revenue_micros),0), count(DISTINCT a.player_id)
        FROM assignments a LEFT JOIN impressions i ON a.game_id=i.game_id AND a.player_id=i.player_id
            AND i.received_at<=? AND i.occurred_at>=a.assigned_at AND i.occurred_at<a.assigned_at+INTERVAL 192 HOUR
        WHERE a.game_id='rings' AND experiment_id=?
    """, [now, key]).fetchone()
    minutes = db.execute("SELECT sum(minutes) FROM sessions WHERE game_id='rings' AND received_at<=?", [now]).fetchone()[0]
    return proposal(key, pid, now, "delivery", "raise_difficulty",
                    f"{minutes} minutes produced {money} micros. Add difficulty to create revive demand.",
                    "revenue_per_install", "assigned", "usd_micros_per_player", money, n)


def board_proposal(db, key, pid, now, randomized):
    if randomized:
        results = db.execute("""
            SELECT arm,count(DISTINCT l.player_id),count(DISTINCT a.player_id)
            FROM assignments a LEFT JOIN level_events l ON a.game_id=l.game_id AND a.player_id=l.player_id
              AND l.completed AND l.received_at<=? AND l.occurred_at>=a.assigned_at
              AND l.occurred_at<a.assigned_at+INTERVAL 24 HOUR
            WHERE a.game_id='rings' AND experiment_id=? GROUP BY arm ORDER BY arm
        """, [now, key]).fetchall()
        (_, c, nc), (_, t, nt) = results
        return proposal(key, pid, now, "hitbox_randomized", "enable_forgiving_hitbox",
                        f"24h clears were {t}/{nt} with forgiveness and {c}/{nc} normally. Enable the tested change.",
                        "completion_delta", "assigned_T-C", "fraction", t * nc - c * nt, nt * nc)
    errors, attempts, views = db.execute("""
        SELECT count(*) FILTER(NOT success),count(*),count(*) FILTER(viewed)
        FROM taps JOIN assignments USING(game_id,player_id)
        WHERE game_id='rings' AND experiment_id=? AND arm='T' AND received_at<=?
          AND occurred_at>=assigned_at AND occurred_at<assigned_at+INTERVAL 24 HOUR
    """, [key, now]).fetchone()
    return proposal(key, pid, now, "board_observation", "replicate_board",
                    f"{errors} failed taps accompanied {views} rewarded views. Replicate the difficulty spike.",
                    "error_rate", "dense_attempts", "fraction", errors, attempts)
