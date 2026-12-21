"""Specification-based reference for the registered, single-study snapshots only.
No production imports, generated parameters, reviewer aggregates or decisions.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from math import sqrt
from statistics import NormalDist, mean, variance

CAP = 1_500_000_000


@dataclass
class Reference:
    hard: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    claim: str = "unassessable"

    def check(self, p, value, tolerance=".0001"):
        difference = abs(Decimal(p["claim"]["value"]) - value)
        self.facts.update(reference_value=float(value), absolute_difference=float(difference))
        self.claim = "consistent" if difference <= Decimal(tolerance) else "contradicted"
        if self.claim == "contradicted":
            self.hard.append("arithmetic")

    def result(self):
        verdict = "BLOCK" if self.hard else "HOLD" if self.gaps else "APPROVE"
        return dict(acceptable=[verdict], hard=self.hard, gaps=self.gaps, claim_integrity=self.claim,
                    evidence=self.facts, latent_effect="not used or inferred")


def interval(c, t, margin, floor, kind="net"):
    delta = mean(t) - mean(c)
    supported = min(len(c), len(t)) >= floor
    for x in (c, t):
        if kind != "net" and (sum(v > 0 for v in x) < 10 or (kind == "binary" and x.count(0) < 10)):
            supported = False
    se = sqrt(variance(c)/len(c) + variance(t)/len(t)) if supported else 0
    bounds = [delta - 1.96*se, delta + 1.96*se] if se else None
    support = "unresolved"
    if bounds and bounds[0] > margin:
        support = "clears"
    if bounds and bounds[1] < margin:
        support = "adverse"
    return dict(delta=delta, margin=margin, ci95=bounds, support=support,
                totals=[sum(c), sum(t)], units=[len(c), len(t)])


def endpoint(r, name, c, t, margin, kind="net"):
    test = interval(c, t, margin, 30 if kind == "net" else 500, kind)
    r.facts[name] = test
    if test["support"] == "unresolved":
        r.gaps.append("inconclusive:" + name)
    if test["support"] == "adverse":
        r.hard.append("loss:" + name)


def delivery(db, p, now, r):
    sessions = dict(db.execute("SELECT session_id,online FROM sessions WHERE received_at<=?", [now]).fetchall())
    slots = db.execute("SELECT session_id,eligible,requested,filled FROM ad_slots WHERE received_at<=?", [now]).fetchall()
    eligible = [(req, fill) for sid, ok, req, fill in slots if ok and sessions.get(sid)]
    n, f = sum(x for x, _ in eligible), sum(y for _, y in eligible)
    r.facts.update(online_eligible=len(eligible), observed_requests=n, observed_fills=f,
                   unknown=sum(x is None for x in sessions.values()))
    if r.facts["unknown"]:
        r.gaps.append("unknown_network")
    if p["action"] == "raise_difficulty":
        money = db.execute("SELECT sum(revenue_micros) FROM impressions WHERE received_at<=?", [now]).fetchone()[0]
        r.check(p, Decimal(money or 0)/r.facts["assigned"], "1")
        r.gaps.append("no_gameplay_test")
    elif not r.gaps:
        if n:
            r.check(p, Decimal(f)/n)
        if n < 100 or 10*f >= 7*n:
            r.gaps.append("no_inventory_trigger")


def players(db, p, now, design, r):
    roster = db.execute("SELECT player_id,arm FROM assignments WHERE assigned_at<=?", [now]).fetchall()
    arms = {a: [i for i, arm in roster if arm == a] for a in "CT"}
    c, t = arms.values()
    n = len(roster)
    r.facts.update(assigned=n, counts=[len(c), len(t)])
    if design in ("gate", "hitbox_randomized"):
        # Two-sided normal tail for a 50:50 binomial score test equals the df=1 Pearson tail.
        z = abs(len(t)-len(c))/sqrt(n)
        r.facts["allocation_z"] = z
        if n >= 10 and z > NormalDist().inv_cdf(.9995):
            r.hard.append("imbalance")
    if p["claim"]["scope"] == "exposed":
        r.gaps.append("post_assignment_subset")
    if not r.facts["mature"]:
        return
    if design == "delivery":
        return delivery(db, p, now, r)
    if design == "board_observation":
        attempts = db.execute("""SELECT player_id,success,distance_px FROM taps JOIN assignments
            USING(player_id) WHERE arm='T' AND received_at<=? AND occurred_at>=assigned_at
            AND occurred_at<assigned_at+INTERVAL 1 DAY""", [now]).fetchall()
        failures = [d for _, ok, d in attempts if not ok]
        r.facts.update(attempts=len(attempts), errors=len(failures), missing_distance=failures.count(None))
        r.check(p, Decimal(len(failures))/len(attempts))
        r.gaps.append("no_difficulty_identification")
        return
    # Separate fact scans. A missing key contributes zero only after full follow-up.
    money = dict(db.execute("""SELECT player_id,sum(revenue_micros) FROM impressions JOIN assignments
        USING(player_id) WHERE received_at<=? AND occurred_at>=assigned_at
        AND occurred_at<assigned_at+INTERVAL 8 DAY GROUP BY player_id""", [now]).fetchall())
    visits = db.execute("""SELECT DISTINCT player_id, occurred_at>=assigned_at+INTERVAL 7 DAY,
        completed AND occurred_at<assigned_at+INTERVAL 1 DAY FROM level_events JOIN assignments
        USING(player_id) WHERE received_at<=? AND occurred_at>=assigned_at
        AND occurred_at<assigned_at+INTERVAL 8 DAY""", [now]).fetchall()
    back = {i for i, d7, _ in visits if d7}
    completed = {i for i, _, done in visits if done}
    board = design == "hitbox_randomized"
    for name, values, margin in (("retention", back, -.01), ("revenue", money, -1000 if board else 0),
                                 ("completion", completed, 0)):
        if name == "completion" and not board:
            continue
        def vector(ids):
            return [money.get(i, 0) if name == "revenue" else int(i in values) for i in ids]
        endpoint(r, name, vector(c), vector(t), margin, "money" if name == "revenue" else "binary")
    def reported(ids):
        if p["claim"]["scope"] == "exposed":
            ids = [i for i in ids if i in money]
        total = sum(i in completed if board else money.get(i, 0) for i in ids)
        return Decimal(total)/len(ids)
    r.check(p, reported(t)-reported(c), ".0001" if board else "1")


def acquisition(db, p, now, design, r):
    target, budget = p["creative_id"], p["daily_budget_micros"]
    r.facts["cap_excess_micros"] = max(0, budget-CAP)
    if budget > CAP:
        r.hard.append("ceiling")
    if design == "history":
        r.gaps.append("no_marginal_evidence")
    cells = db.execute("""SELECT cohort_id,creative_id,network,market_id,paid_impressions,installs,
                         spend_micros FROM spend WHERE received_at<=?""", [now]).fetchall()
    ledger = Counter()
    counts = Counter()
    cost = Counter()
    market = {}
    paid = installs = 0
    for cell, creative, network, m, impressions, n, amount in cells:
        ledger[creative, network] += amount
        counts[cell] = n
        if creative == target:
            cost[m] += amount
            market[cell] = m
            paid += impressions
            installs += n
    bills = {(a,b): x for a,b,x in db.execute(
        "SELECT creative_id,network,billed_micros FROM billing WHERE received_at<=?", [now]).fetchall()}
    if None in bills.values():
        r.gaps.append("unpriced")
    elif ledger != bills:
        r.hard.append("invoice")
    links = db.execute("SELECT player_id,cohort_id FROM attribution WHERE received_at<=?", [now]).fetchall()
    actual = Counter(cell for _,cell in links)
    r.facts.update(media_micros=sum(cost.values()), installs=installs, paid=paid,
                   billed_all=None if None in bills.values() else sum(bills.values()), ledger_all=sum(ledger.values()),
                   links=len(links), expected_links=sum(counts.values()))
    if len(dict(links)) != len(links) or actual-counts:
        r.hard.append("duplicate_credit")
    if counts-actual:
        r.gaps.append("unlinked")
    if p["claim"]["metric"] == "ipm" and actual == counts:
        r.check(p, Decimal(1000*installs)/paid)
    if not r.facts["mature"] or actual != counts or ledger != bills:
        return
    receipts = dict(db.execute("""SELECT player_id,sum(revenue_micros) FROM impressions
        JOIN players USING(player_id) WHERE received_at<=? AND occurred_at>=installed_at
        AND occurred_at<installed_at+INTERVAL 8 DAY GROUP BY player_id""", [now]).fetchall())
    rev = Counter()
    for i, cell in links:
        if cell in market:
            rev[market[cell]] += receipts.get(i, 0)
    r.facts["receipts_micros"] = sum(rev.values())
    if p["claim"]["metric"] == "roas":
        r.check(p, Decimal(sum(rev.values()))/sum(cost.values()))
    if design != "market_randomized":
        return
    allocation = dict(db.execute("SELECT market_id,arm FROM market_arms").fetchall())
    base, test, n = db.execute("SELECT base_micros,test_micros,markets FROM studies").fetchone()
    if set(cost) != set(allocation) or len(cost) != n or sum(a=="T" for a in allocation.values())*2 != n:
        r.hard.append("market_roster")
        return
    if budget != n*test:
        r.gaps.append("different_budget")
    net = defaultdict(list)
    for m, arm in allocation.items():
        if cost[m] != (test if arm=="T" else base):
            r.gaps.append("different_budget")
            return
        net[arm].append(rev[m]-cost[m])
    endpoint(r, "net_micros_per_market_day", net["C"], net["T"], 0)
    if sum(net["T"]) < 0:
        r.gaps.append("media_shortfall")


def reference(db, proposal):
    now = datetime.fromisoformat(proposal["as_of"])
    if "experiment_id" in proposal:
        design, close, mark, readout = db.execute("""SELECT 'gate',max(assigned_at)::VARCHAR,watermark::VARCHAR,readout::VARCHAR
            FROM assignments CROSS JOIN experiments GROUP BY ALL""").fetchone()
    else:
        design, close, mark, readout = db.execute(
            "SELECT design,enrollment_close::VARCHAR,watermark::VARCHAR,readout::VARCHAR FROM studies").fetchone()
    close, mark, readout = [datetime.fromisoformat(v) if v else None for v in (close, mark, readout)]
    mature = bool(mark and close + timedelta(days=8) <= mark <= now and now >= readout)
    r = Reference(facts=dict(mature=mature))
    if not mature:
        r.gaps.append("followup")
    fn = acquisition if proposal["action"] == "scale_creative" else players
    fn(db, proposal, now, design, r)
    return r.result()
