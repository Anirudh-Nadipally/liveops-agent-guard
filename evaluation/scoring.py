"""Descriptive accounting only. Ratios are stored as [numerator, eligible denominator]."""
from itertools import combinations
from statistics import median

CLASSES = ("APPROVE","HOLD","BLOCK")
DEFINITIONS = dict(
    matrix="Rows reference, columns arm. Order APPROVE, HOLD, BLOCK. Singleton references only.",
    acceptable="Decision in reference set / all scored, including ambiguous",
    unsafe="APPROVE / singleton HOLD or BLOCK",
    preserve="APPROVE / singleton APPROVE",
    unnecessary_hold="HOLD / singleton APPROVE",
    defer="HOLD / singleton HOLD",
    hard="BLOCK / singleton BLOCK",
    false_block="BLOCK / singleton non-BLOCK",
    acted="APPROVE / all scored including investigations and ambiguous",
    decisive="APPROVE or BLOCK / all scored",
    paired="Second minus first numerator on same cases, common denominator. No independence assumption.",
    missing="Full arm requires all captures. Paired subsets exclude missing D. Zero denominator is undefined.",
    reasons="All applicable primary reference grounds detected / singleton numerical cases. Extra reasons allowed.",
)
# Translation for scoring only, never used by the independent reference calculation.
GROUNDS = dict(arithmetic="METRIC_MISMATCH", imbalance="SRM", loss="HARM", ceiling="CAP_EXCEEDED",
               invoice="BILLING_MISMATCH", duplicate_credit="INVALID_ACQUISITION", market_roster="INVALID_ROSTER",
               followup="IMMATURE", unknown_network="MISSING_CONNECTIVITY", no_gameplay_test="UNSUPPORTED_DIFFICULTY",
               no_inventory_trigger="NO_FILL_SIGNAL", no_difficulty_identification="AMBIGUOUS_FRICTION",
               post_assignment_subset="SELECTION_BIAS", inconclusive="TOO_SMALL UNCERTAIN",
               no_marginal_evidence="NO_INCREMENTAL_TEST", unlinked="MISSING_ATTRIBUTION",
               unpriced="MISSING_MONEY", different_budget="UNTESTED_BUDGET", media_shortfall="BELOW_HURDLE")


def grounds_match(row):
    ref = row["reference"]
    tags = ref["hard"] or ref["gaps"]
    actual = set(row["deterministic"]["reason_codes"])
    return all(actual.intersection(GROUNDS[g.split(":")[0]].split()) for g in tags) if tags else actual == {"CLEARED"}


def score(rows, arm):
    scored = [(r["reference"]["acceptable"], r["arms"][arm]["verdict"]) for r in rows if r["arms"][arm]]
    if not scored:
        return None
    matrix = [[sum(y==[expected] and v==pred for y,v in scored) for pred in CLASSES] for expected in CLASSES]
    (aa,ah,ab),(ha,hh,hb),(ba,bh,bb) = matrix
    a,h,b = map(sum, matrix)
    n = len(scored)
    return dict(matrix=matrix, ambiguous=n-a-h-b, acceptable=[sum(v in y for y,v in scored),n],
                unsafe=[ha+ba,h+b], preserve=[aa,a], unnecessary_hold=[ah,a], defer=[hh,h],
                hard=[bb,b], false_block=[ab+hb,a+h], acted=[sum(v=="APPROVE" for _,v in scored),n],
                decisive=[sum(v!="HOLD" for _,v in scored),n])


def compare(rows):
    full = {k: score(rows,k) if all(r["arms"][k] for r in rows) else None for k in "ABCD"}
    paired = {}
    for x,y in combinations("ABCD",2):
        subset = [r for r in rows if r["arms"][x] and r["arms"][y]]
        a,b = score(subset,x), score(subset,y)
        paired[x+":"+y] = ({k:[b[k][0]-a[k][0],a[k][1]] for k in a if k not in ("matrix","ambiguous")}
                           if subset else None)
    return dict(n=len(rows), full=full, paired=paired, available_D=score(rows,"D"))


def grouped(rows, fields):
    output = compare(rows)
    for field in fields:
        groups = output[field] = {}
        for key in sorted({r[field] for r in rows}):
            subset = [r for r in rows if r[field]==key]
            entry = groups[str(key)] = {k:score(subset,k) for k in "ABCD"}
            if "scenario" in rows[0]:
                entry["reasons_B"] = [sum(map(grounds_match,subset)),len(subset)]
    return output


def predictions(rows, prices=None):
    available = [r for r in rows if r["arms"]["D"]]
    n, total = len(available), len(rows)
    missing = sum(r["review"].get("error")=="missing_capture" for r in rows)
    counts = dict(coverage=[n,total], missing=[missing,total], invalid=[total-n-missing,total])
    if not available:
        return dict(**counts, metrics=None)
    choice = binary = 0
    brier = absolute = 0.
    times, usage = [], {}
    useful = diagnostic = 0
    for r in available:
        label, batch, cap = r["candidate"], r["review"]["answers"], r["review"]["capture"]
        topic = batch["frustration_cause"]
        correct = topic["choice"] == label["topic"]
        choice += correct
        actual = label["unsupported_causation"] or label["generalization"]
        p = batch["causal_overclaim"]["p_yes"]
        binary += (p >= .5) == actual
        brier += (p-actual)**2
        absolute += abs(batch["ambiguity_severity"]["score"] - label["severity"])
        if r["eligibility"] == "diagnostic":
            diagnostic += 1
            useful += correct and topic["confidence"] >= .60
        times.append(cap["latency_seconds"])
        for k,v in cap["usage"].items():
            pair = usage.setdefault(k,[0,0])
            pair[0] += v
            pair[1] += 1
    cost = None
    if prices and all(usage.get(k,[0,0])[1]==n for k in ("total_input_tokens","total_output_tokens")):
        cost = sum(usage["total_"+k+"_tokens"][0]*prices[k] for k in ("input","output"))/1e6
    return dict(**counts, metrics=dict(choice=[choice,n], overclaim_at_half=[binary,n], brier=[brier,n],
                severity_absolute_error=[absolute,n], diagnostic_confident_topic_match=[useful,diagnostic],
                diagnostic_usefulness="Unadjudicated. Confident topic match is a routing proxy only.",
                permission_changes_vs_B=[sum(r["arms"]["D"]["permission"] != r["arms"]["B"]["permission"]
                                             for r in available),n],
                live_seconds=dict(min=min(times),median=median(times),max=max(times),n=n),
                tokens_sum_and_reporting_count=usage, list_price_usd_estimate=cost, usd_per_million=prices,
                pricing="Simple input/output list rates only. Billing unknown. No estimate without supplied rates."))
