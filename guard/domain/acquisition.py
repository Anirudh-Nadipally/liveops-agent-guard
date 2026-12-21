"""Acquisition accounting at matched cohort grain and inference at market grain."""
from collections import defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

from guard import stats
from .policy import CAP, HURDLE, MIN_MARKETS, WEIGHTS, ratio, study

TOTALS = ("paid_impressions", "clicks", "installs", "spend_micros", "tutorials", "returns", "revenue_micros")


def aggregate(cells, complete):
    totals = {k: sum(c[k] for c in cells) if all(c[k] is not None for c in cells) else None for k in TOTALS}
    n, paid, cost = (totals[k] for k in ("installs", "paid_impressions", "spend_micros"))
    if not complete:
        for k in ("tutorials", "returns", "revenue_micros"):
            totals[k] = None
    revenue = totals["revenue_micros"]
    return dict(**totals, ctr=ratio(totals["clicks"], paid), ipm=ratio(1000 * n, paid),
                cpi_micros=ratio(cost, n), tutorial_rate=ratio(totals["tutorials"], n),
                retention_d7=ratio(totals["returns"], n), revenue_per_install=ratio(revenue, n),
                roas=ratio(revenue, cost), contribution_micros=(
                    revenue - cost if revenue is not None and cost is not None else None))


def _audit(db, game, key, now):
    # Include links lost by an inner join and collisions spanning different players.
    checks = db.execute("""
        WITH links AS (
            SELECT a.*, p.installed_at, p.geo, p.creative_id
            FROM attribution a JOIN spend s USING (game_id,cohort_id)
            LEFT JOIN players p USING (game_id,player_id)
            WHERE a.game_id=$game AND s.study_id=$key AND s.received_at <= $now
              AND a.received_at <= $now
        ), conflicts AS (
            SELECT player_id FROM impressions WHERE game_id=$game AND received_at <= $now
            QUALIFY count(*) OVER (PARTITION BY impression_id)>1
            UNION ALL
            SELECT player_id FROM level_events WHERE game_id=$game AND received_at <= $now
            QUALIFY count(*) OVER (PARTITION BY event_id)>1
        )
        SELECT count(*) FILTER (installed_at IS NULL OR installed_at > received_at),
               count(*) FILTER (geo IS NULL OR creative_id IS NULL),
               (SELECT count(*) FROM conflicts WHERE player_id IN (SELECT player_id FROM links))
        FROM links
    """, dict(game=game, key=key, now=now)).fetchone()
    return dict(orphan_or_invalid_links=checks[0], missing_dimensions=checks[1], duplicate_fact_rows=checks[2])


def economics(db, game, key, now):
    meta = study(db, game, key, now)
    if not meta:
        return {"creatives": {}}, {"NO_STUDY"}
    cur = db.execute(Path(__file__).with_name("acquisition.sql").read_text(),
                     dict(game=game, study=key, now=now))
    fields = [d[0] for d in cur.description]
    cells = [dict(zip(fields, r)) for r in cur.fetchall()]
    reasons = set()
    audit = _audit(db, game, key, now)
    if audit["orphan_or_invalid_links"] or audit["duplicate_fact_rows"]:
        reasons.add("INVALID_ACQUISITION")
    if audit["missing_dimensions"]:
        reasons.add("MISSING_ATTRIBUTION")
    if not cells:
        reasons.add("NO_SPEND_DATA")
    if not meta["complete"]:
        reasons.add("IMMATURE")
    billed = {(a, b): v for a, b, v in db.execute("""
        SELECT creative_id, network, billed_micros FROM billing
        WHERE game_id=? AND study_id=? AND received_at<=? ORDER BY creative_id, network
    """, [game, key, now]).fetchall()}
    costs = defaultdict(int)
    groups = defaultdict(list)
    late = []
    mark = datetime.fromisoformat(meta["watermark"]) if meta["watermark"] else None
    for cell in cells:
        cost = cell["spend_micros"]
        if cost is None or cell["missing"]:
            reasons.add("MISSING_MONEY")
        if cost == 0:
            reasons.add("ZERO_SPEND")
        if (not 0 <= cell["installs"] <= cell["clicks"] <= cell["paid_impressions"]
                or (cost is not None and cost < 0) or cell["bad"] or cell["duplicates"]
                or cell["linked"] > cell["installs"]):
            reasons.add("INVALID_ACQUISITION")
        if cell["linked"] < cell["installs"]:
            reasons.add("MISSING_ATTRIBUTION")
        day = cell["acquired"]
        if not meta["start"][:10] <= day.isoformat() < meta["close"][:10]:
            reasons.add("INVALID_ACQUISITION")
        if not mark or day + timedelta(days=9) > mark.date():
            late.append(cell["cohort_id"])
        costs[cell["creative_id"], cell["network"]] += cost or 0
        groups[cell["creative_id"]].append(cell)
    if set(billed) != set(costs) or None in billed.values():
        reasons.add("MISSING_MONEY")
    elif all(c["spend_micros"] is not None for c in cells) and billed != costs:
        reasons.add("BILLING_MISMATCH")
    if late:
        reasons.add("IMMATURE")
    complete = not reasons.difference({"ZERO_SPEND"})
    evidence = dict(source_query_id="acquisition.sql:v2", timing=meta, audit=audit, cells=len(cells),
                    incomplete_cells=late, attributed=sum(c["linked"] for c in cells),
                    reported=sum(c["installs"] for c in cells),
                    billed_micros=sum(billed.values()) if billed and None not in billed.values() else None,
                    spend_micros=sum(costs.values()) if cells and all(c["spend_micros"] is not None for c in cells) else None,
                    creatives={}, geo_weights={k: float(v) for k, v in WEIGHTS.items()})
    for creative, rows in groups.items():
        a = evidence["creatives"][creative] = aggregate(rows, complete)
        a["geo"] = geo = {g: aggregate([r for r in rows if r["geo"] == g], complete)
                          for g in sorted({r["geo"] for r in rows})}
        a["standard_roas"] = None
        if set(geo) == set(WEIGHTS) and all(v["roas"] is not None for v in geo.values()):
            a["standard_roas"] = float(standard(a))
    if meta["design"] == "market_randomized" and cells:
        if len(groups) != 1:
            reasons.add("INVALID_ROSTER")
        else:
            _market_test(db, game, key, now, meta, cells, evidence, reasons)
    return evidence, reasons


def standard(a):
    return sum(w * Fraction(a["geo"][g]["revenue_micros"], a["geo"][g]["spend_micros"])
               for g, w in WEIGHTS.items())


def incremental(markets):
    # A market contributes one net outcome regardless of its installs or media rows.
    net = {arm: [rev - HURDLE * cost for _, k, cost, rev in markets if k == arm] for arm in "CT"}
    suppression = "TOO_SMALL" if min(map(len, net.values())) < MIN_MARKETS else None
    return stats.endpoint(net["C"], net["T"], 0, suppression=suppression)


def _market_test(db, game, key, now, meta, cells, evidence, reasons):
    roster = db.execute("""
        SELECT market_id, arm, assigned_at <= ?::TIMESTAMPTZ FROM market_arms
        WHERE game_id=? AND study_id=? AND creative_id=? AND assigned_at<=? ORDER BY market_id
    """, [meta["start"], game, key, cells[0]["creative_id"], now]).fetchall()
    n, base, test = meta["markets"], meta["base_micros"], meta["test_micros"]
    grouped = defaultdict(list)
    for cell in cells:
        grouped[cell["market_id"]].append(cell)
    if (not n or len(roster) != n or set(grouped) != {k for k, _, _ in roster}
            or any(not valid for _, _, valid in roster) or not base or not test or not 0 < base < test
            or len({c["acquired"] for c in cells}) != 1):
        reasons.add("INVALID_ROSTER")
        return
    c = sum(arm == "C" for _, arm, _ in roster)
    evidence["allocation"] = dict(C=c, T=n - c, design="complete randomization, equal counts fixed")
    if 2 * c != n:
        reasons.add("INVALID_ROSTER")
        return
    if reasons.intersection({"IMMATURE", "INVALID_ACQUISITION", "MISSING_MONEY", "MISSING_ATTRIBUTION",
                             "BILLING_MISMATCH", "ZERO_SPEND"}):
        return
    markets = [(k, arm, sum(x["spend_micros"] for x in grouped[k]),
                sum(x["revenue_micros"] for x in grouped[k])) for k, arm, _ in roster]
    if any(cost != (base if arm == "C" else test) for _, arm, cost, _ in markets):
        reasons.add("UNTESTED_BUDGET")
        return
    result, reason = incremental(markets)
    result.update(unit="usd_micros_per_market_day", contrast="T-C", min_markets_per_arm=MIN_MARKETS,
                  incremental_spend_micros=test - base, tested_daily_total_micros=n * test,
                  incremental_revenue_micros=float(stats.difference(result) + HURDLE * (test - base))
                  if result["delta"] is not None else None,
                  definition="market revenue minus hurdle times spend, fixed two-sided 95% interval")
    for arm in "CT":
        arm_cells = [x for k, a, _ in roster if a == arm for x in grouped[k]]
        result[arm]["economics"] = aggregate(arm_cells, True)
    if reason:
        reasons.add(reason)
    treatment = result["T"]["economics"]
    if treatment["revenue_micros"] < HURDLE * treatment["spend_micros"]:
        reasons.add("BELOW_HURDLE")
    evidence["incremental"] = result


def assess(db, p, now):
    e, codes = economics(db, p["game_id"], p["study_id"], now)
    e.update(daily_cap_micros=CAP, payback_hurdle=HURDLE,
             rationale="Bound one day of capital and require media recovery within 192 hours.",
             units="USD micros, fractions, IPM per 1000 paid impressions. D0–D7 contribution excludes other costs.")
    if p["daily_budget_micros"] > CAP:
        codes.add("CAP_EXCEEDED")
    a = e["creatives"].get(p["creative_id"])
    ref = e["creatives"].get(p["reference_id"])
    limitation = ("Historical attributed return cannot price additional traffic. Market inference assumes "
                  "no spillover or organic substitution. This horizon cannot establish lifetime profit.")
    if not a:
        return e, codes | {"NO_SPEND_DATA"}, None, limitation
    meta = e["timing"]
    if p["comparison"] != meta["design"]:
        codes.add("DESIGN_MISMATCH")
    if p["reference_id"] is not None and not ref:
        codes.add("NO_SPEND_DATA")
    if not a["installs"]:
        codes.add("ZERO_INSTALLS")
    observed = None
    if p["claim"]["metric"] == "ipm":
        if a["paid_impressions"] and not codes.intersection({"MISSING_ATTRIBUTION", "INVALID_ACQUISITION"}):
            observed = Fraction(1000 * a["installs"], a["paid_impressions"])
    elif a["roas"] is not None:
        observed = Fraction(a["revenue_micros"], a["spend_micros"])
    if meta["design"] == "market_randomized":
        if not meta["markets"] or not meta["test_micros"] or p["daily_budget_micros"] != meta["markets"] * meta["test_micros"]:
            codes.add("UNTESTED_BUDGET")
        if "incremental" not in e and not codes:
            codes.add("MISSING_EVIDENCE")
    else:
        codes.add("NO_INCREMENTAL_TEST")
        if a["roas"] is not None and a["revenue_micros"] < HURDLE * a["spend_micros"]:
            codes.add("BELOW_HURDLE")
        if ref and a["standard_roas"] is not None and ref["standard_roas"] is not None:
            pooled = Fraction(a["revenue_micros"], a["spend_micros"]) - Fraction(ref["revenue_micros"], ref["spend_micros"])
            adjusted = standard(a) - standard(ref)
            e.update(blended_gap=float(pooled), fixed_mix_gap=float(adjusted))
            if pooled > 0 and adjusted <= 0:
                codes.add("MIX_SHIFT")
    if "incremental" in e:
        result = e["incremental"]
        if result["reason"] == "HARM":
            e["assessment"] = "The entire interval for incremental contribution lies below zero."
        elif result["reason"]:
            e["assessment"] = "The tested increase fails to establish positive incremental contribution."
        else:
            e["assessment"] = "The tested increase clears the incremental hurdle."
    elif "MIX_SHIFT" in codes:
        e["assessment"] = "The blended ROAS advantage disappears under the fixed geographic spend mix."
    elif "BELOW_HURDLE" in codes:
        e["assessment"] = "Observed ad revenue falls short of media cost despite the acquisition volume."
    elif a["roas"] is None:
        e["assessment"] = "Complete matched payback is unavailable."
    else:
        e["assessment"] = "The pooled return describes existing traffic only."
    return e, codes, observed, limitation
