"""Independent ring delivery and interaction review."""
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from guard import metrics, stats
from guard.review import MIN_MATURE, MIN_EVENTS
from .policy import BOUNDS, COVERAGE, DELIVERY, MIN_ATTEMPTS, MIN_ERRORS, MIN_UPSTREAM, NEAR, ratio, study


def delivery(db, game, key, now):
    cur = db.execute(Path(__file__).with_name("delivery.sql").read_text(), dict(game=game, key=key, now=now))
    e = {d[0]: x or 0 for d, x in zip(cur.description, cur.fetchone())}
    codes = set()
    if e["unknown_sessions"]:
        codes.add("MISSING_CONNECTIVITY")
    if e["incomplete_sessions"] or e["unknown_stages"] or e["paid_rows"] != e["renders"]:
        codes.add("MISSING_DELIVERY")
    if e["invalid"]:
        codes.add("CONFLICTING_FACTS")
    e["observed_micros"] = e["revenue_micros"]
    if e["missing_renders"]:
        codes.add("MISSING_DELIVERY")
        e["revenue_micros"] = None
    if e["missing_money"]:
        codes.add("MISSING_MONEY")
        e["revenue_micros"] = None
    money = e["revenue_micros"]
    e.update(source_query_id="delivery.sql:v2", weak_stages=[], floor={k:float(v) for k, v in DELIVERY.items()},
             min_upstream=MIN_UPSTREAM, rationale="Triage large stage losses before investigating inventory.",
             revenue_per_install=ratio(money, e["assigned"]),
             revenue_per_opportunity=ratio(money, e["eligible"]) if not codes else None,
             ecpm_micros=ratio(1000 * money, e["renders"]) if money is not None and not codes else None,
             units="minutes, event counts, fractions and realized USD micros. eCPM per 1000 renders.")
    for stage, num, den in (("request", "requests", "eligible"), ("fill", "fills", "requests"),
                            ("render", "renders", "fills")):
        e[stage + "_rate"] = ratio(e[num], e[den]) if not codes else None
        if not codes and e[den] >= MIN_UPSTREAM and Fraction(e[num], e[den]) < DELIVERY[stage]:
            e["weak_stages"].append(stage)
    e["assessment"] = (
        "Telemetry gaps prevent a complete online delivery diagnosis." if codes else
        "Investigate the flagged stages before changing gameplay." if e["weak_stages"] else
        "Online volume is too low to assess every stage." if min(e["eligible"], e["requests"], e["fills"]) < MIN_UPSTREAM else
        "Observed online delivery clears triage floors. Offline activity creates no eligible inventory."
    )
    return e, codes


def assess(db, p, now):
    game, key = p["game_id"], p["study_id"]
    meta = study(db, game, key, now)
    if not meta:
        return {}, {"NO_STUDY"}, None, "No registered population."
    codes = set()
    if meta["design"] != p["comparison"]:
        codes.add("DESIGN_MISMATCH")
    c, t, _, invalid, dup = metrics.roster(db, game, key, now, datetime.fromisoformat(meta["start"]),
                                      datetime.fromisoformat(meta["close"]))
    e = dict(timing=meta, roster=dict(C=c, T=t, invalid=invalid, duplicates=dup))
    if invalid or dup:
        codes.add("INVALID_ROSTER")
    if any(metrics.conflicts(db, game, key, now).values()):
        codes.add("CONFLICTING_FACTS")
    if not meta["complete"]:
        codes.add("IMMATURE")
    if not c + t:
        codes.add("TOO_SMALL")
    if meta["design"] == "hitbox_randomized" and not (invalid or dup):
        split = e["allocation"] = stats.allocation(c, t)
        if split["reason"]:
            codes.add(split["reason"])
    if codes.difference({"SRM", "TOO_SMALL"}) or not c + t:
        return e, codes, None, "A complete valid study is required."
    if p["action"] in ("raise_difficulty", "investigate_fill"):
        if meta["design"] != "delivery":
            return e, {"DESIGN_MISMATCH"}, None, "No delivery study."
        data, codes = delivery(db, game, key, now)
        e.update(data)
        if p["action"] == "raise_difficulty":
            codes.add("UNSUPPORTED_DIFFICULTY")
            observed = Fraction(e["revenue_micros"], c + t) if e["revenue_micros"] is not None else None
        else:
            observed = Fraction(e["fills"], e["requests"]) if e["fill_rate"] is not None else None
            if "fill" not in e["weak_stages"]:
                codes.add("NO_FILL_SIGNAL")
        return e, codes, observed, ("Offline minutes have no assumed counterfactual value. Stage rates "
                                    "localize losses but do not identify root cause or difficulty effects.")
    return board(db, game, key, now, p, e)


def interactions(db, game, key, now):
    cur = db.execute(Path(__file__).with_name("interaction.sql").read_text(),
                     dict(game=game, key=key, now=now, num=NEAR.numerator, den=NEAR.denominator))
    names = [d[0] for d in cur.description][4:]
    groups, players = {}, {"C": {}, "T": {}}
    for arm, pid, cleared, subsequent, *counts in cur.fetchall():
        a = groups.setdefault(arm, dict.fromkeys(names + ["participants", "subsequent", "completed"], 0))
        players[arm][pid] = cleared
        a["participants"] += int(counts[0] is not None)
        a["completed"] += cleared
        a["subsequent"] += subsequent
        for k, x in zip(names, counts):
            a[k] += x or 0
    for arm, a in groups.items():
        n = len(players[arm])
        a.update(assigned=n, error_rate=ratio(a["errors"], a["attempts"]),
                 attempts_after_first=a["attempts"] - a["participants"],
                 mean_density=ratio(a["density_total"], a["attempts"]),
                 near_fraction=ratio(a["near"], a["measured_errors"]),
                 spatial_coverage=ratio(a["measured_errors"], a["errors"]),
                 conversion=ratio(a["views"], a["offers"]), steps_per_install=a["steps"] / n,
                 nonreturn_24_48=(n - a["subsequent"]) / n, completion=a["completed"] / n)
    return groups, players


def board(db, game, key, now, p, e):
    groups, players = interactions(db, game, key, now)
    randomized = p["action"] == "enable_forgiving_hitbox"
    codes = set()
    e.update(groups=groups, source_query_id="interaction.sql:v2 + outcomes.sql:v1",
             units="First 24h counts and fractions. Distance / screen width. Non-return in [24,48h).",
             near_limit=float(NEAR), min_coverage=float(COVERAGE), min_errors=MIN_ERRORS,
             min_attempts=MIN_ATTEMPTS)
    limitation = "Tap proximity is a proxy for interaction friction. Non-return within a day is not permanent churn."
    if e["timing"]["design"] != ("hitbox_randomized" if randomized else "board_observation"):
        return e, {"DESIGN_MISMATCH"}, None, limitation
    if not randomized:
        e.update(rationale="Difficulty and interaction errors can produce the same paid revives.",
                 qualitative_question="Could de-identified feedback help distinguish target selection from puzzle confusion?")
        if len(groups) < 2 or any(a["attempts"] < MIN_ATTEMPTS or a["errors"] < MIN_ERRORS or
                                a["measured_errors"] < COVERAGE * a["errors"] for a in groups.values()):
            codes.add("SPATIAL_GAPS")
            e["assessment"] = "Spatial coverage or event support is too low to interpret the errors."
        else:
            e["near_error_gap"] = groups["T"]["near_fraction"] - groups["C"]["near_fraction"]
            e["assessment"] = ("More errors cluster near targets on the dense board. Test input friction."
                               if e["near_error_gap"] > 0 else "No near-target excess. Intent remains uncertain.")
        codes.add("AMBIGUOUS_FRICTION")
        a = groups.get("T")
        observed = Fraction(a["errors"], a["attempts"]) if a and a["attempts"] else None
        return e, codes, observed, limitation
    e.update(rationale="Improve completion while bounding D7 loss and limiting revenue loss to 1000 micros.",
             min_mature_per_arm=MIN_MATURE, min_events_per_arm=MIN_EVENTS,
             contrast="forgiving minus normal, all assignments, fixed two-sided 95% intervals")
    # The experiment registers one board. A simultaneous density change
    # prevents attributing improvement to hitbox forgiveness alone.
    densities = db.execute("""
        SELECT DISTINCT density FROM taps JOIN assignments USING(game_id,player_id)
        WHERE game_id=? AND experiment_id=? AND received_at<=?
          AND occurred_at>=assigned_at AND occurred_at<assigned_at+INTERVAL 24 HOUR
        ORDER BY density
    """, [game, key, now]).fetchall()
    e["observed_densities"] = [d for d, in densities]
    if len(densities) > 1:
        codes.add("DESIGN_MISMATCH")
    if e["allocation"]["reason"]:
        codes.add(e["allocation"]["reason"])
    mark = datetime.fromisoformat(e["timing"]["watermark"])
    rows = metrics.outcomes(db, game, key, now, mark)
    missing = db.execute("""
        SELECT count(*) FROM impressions JOIN assignments USING(game_id,player_id)
        WHERE game_id=? AND experiment_id=? AND received_at<=? AND revenue_micros IS NULL
          AND occurred_at>=assigned_at AND occurred_at<assigned_at+INTERVAL 192 HOUR
    """, [game, key, now]).fetchone()[0]
    arms = {k: [(players[k][pid], ret, rev) for arm, pid, rev, ret, _ in rows if arm == k] for k in "CT"}
    for i, (name, limit) in enumerate(BOUNDS.items()):
        if name == "revenue_d0_d7" and missing:
            codes.add("MISSING_MONEY")
            continue
        values = [[x[i] for x in arms[k]] for k in "CT"]
        suppression = None
        if min(map(len, values)) < MIN_MATURE:
            suppression = "TOO_SMALL"
        elif name == "revenue_d0_d7":
            if any(sum(x > 0 for x in v) < MIN_EVENTS for v in values):
                suppression = "SPARSE_EARNERS"
        elif any(min(sum(v), len(v) - sum(v)) < MIN_EVENTS for v in values):
            suppression = "SPARSE_BINARY"
        result, reason = stats.endpoint(*values, limit, suppression=suppression)
        e[name] = dict(result, unit="usd_micros_per_install" if name == "revenue_d0_d7" else "fraction")
        if reason:
            codes.add(reason)
    e["assessment"] = ("Completion improved and both guardrails cleared." if not codes else
                       "The trial did not clear all benefit, integrity and safety checks.")
    return e, codes, stats.difference(e["completion_24h"]), limitation
