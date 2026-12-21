"""Static, explicitly selected fields only. No evidence is interpolated into JavaScript."""
from collections import Counter
from html import escape as esc
from pathlib import Path

HERE = Path(__file__).parent

ARM_LABELS = (
    ("A", "Agent alone"),
    ("B", "Math rules"),
    ("C", "Defer all"),
    ("D", "Math + Gemini"),
)


def money(n, signed=False):
    sign = "−" if n < 0 else "+" if signed and n > 0 else ""
    return f"{sign}${abs(n):,.2f}"


def fraction(pair):
    return "%d/%d" % tuple(pair)


def selector(key, label, options):
    choices = "".join(f'<label><input type="radio" name="{key}" value="{i}" '
                      f'{"checked" if not i else ""}><span>{esc(name)}</span></label>'
                      for i, name in enumerate(options))
    return f'<div class="switch" role="radiogroup" aria-label="{label}">{choices}</div>'


def bars(groups, maximum):
    parts = []
    for group, title in zip(groups, ("Control", "Treatment")):
        lines = "".join(f'<div class="bar"><span>{label}</span><div><i style="width:{group[key]/maximum:.4%}"></i>'
                        f'<b>{money(group[key])}</b></div></div>'
                        for key, label in (("spend", "Spend"), ("revenue", "Revenue")))
        parts.append(f'<div class="group"><strong>{title}</strong> · {group["n"]} markets{lines}</div>')
    return "".join(parts)


def market(s, i, maximum):
    c, t = s["groups"]
    n = c["n"] + t["n"]
    # A decorative guilloche in the margin, outside the bar chart.
    lines = "".join(f'<path d="M-5 {90-j*2} C135 {175-j*3} 190 {12+j*4} 310 {55+j*2} S430 {48-j*4} 505 {8+j*3}"/>'
                    for j in range(17))
    return f"""
    <div data-study="{i}" {'hidden' if i else ''}>
      <div class="figure">
        <div class="average">
          <div class="label">Treatment average · D0–D7 ROAS</div>
          <div class="multiple">{s['roas']:.2f}×</div>
          <p>Each $1 spent returned <strong>{money(s['roas'])}</strong> in attributed ad revenue through day 7.</p>
          <small>This measures revenue recovery. Other costs and lifetime profit remain unknown.</small>
          <svg viewBox="0 0 500 120" preserveAspectRatio="none" aria-hidden="true">{lines}</svg>
        </div>
        <div class="plot">
          <div class="plothead"><h3>Spend and revenue</h3><span>USD per market</span></div>
          {bars(s['groups'], maximum)}
          <small>{n} markets randomized · One acquisition day</small>
        </div>
      </div>
    </div>"""


def result(s, i, extent):
    pos = lambda x: 50 + x * 50 / extent
    low, high = s["lower"], s["upper"]
    return f"""
    <div class="answer {esc(s['verdict'].lower())}" data-study="{i}" {'hidden' if i else ''}>
      <div>
        <div class="label">Treatment − control · per market</div>
        <div class="equation">
          <span>{money(s['gain'])}<small>Extra revenue</small></span> −
          <span>{money(s['cost'])}<small>Extra spend</small></span> =
          <span>{money(s['net'], True)}<small>Contribution Δ</small></span>
        </div>
      </div>
      <div class="interval">
        <div class="label">95% interval · contribution Δ</div>
        <div class="axis" aria-hidden="true">
          <i style="left:{pos(low):.4f}%;width:{pos(high)-pos(low):.4f}%"></i>
          <b style="left:{pos(s['net']):.4f}%"></b>
        </div>
        <strong>{money(low, True)} to {money(high, True)}</strong>
        <small>Break-even at $0</small>
      </div>
      <div class="ruling">
        <strong>{esc(s['verdict'])} · ${s['budget']:,.0f} proposal</strong>
        <p>{esc(s['follow'])}</p>
      </div>
    </div>"""


def comparison(data):
    lines = []
    for arm, name in ARM_LABELS:
        cells = []
        for k in ("acceptable", "unsafe", "preserve"):
            count, total = pair = data["scores"][arm][k]
            ticks = "".join('<i></i>' if i < count else '<i class="empty"></i>' for i in range(total))
            cells.append(f'<td>{fraction(pair)}<span class="ticks" aria-hidden="true">{ticks}</span></td>')
        lines.append(f'<tr><th scope="row">{esc(name)}</th>{"".join(cells)}</tr>')
    return f"""
    <table aria-label="Qualitative decisions against author candidate references">
      <thead><tr><th scope="col">Reviewer</th><th scope="col">Acceptable<br>decisions</th>
      <th scope="col">Unsafe approvals<br>(should hold)</th><th scope="col">Legitimate approvals<br>kept</th></tr></thead>
      <tbody>{''.join(lines)}</tbody>
    </table>"""


def narrative(data, key, i):
    row, inp = data["rows"][key], data["inputs"][key]
    summ = inp["summary"]
    hybrid, ans = row["hybrid"], row["review"]["answers"]
    claim = ans["causal_overclaim"]
    rules = hybrid["thresholds"]
    if key == "q05":
        badge = "Single Failure Case — separate board-hitbox study"
        score, topic = ans["ambiguity_severity"], ans["frustration_cause"]
        context = f"""The forgiving hitbox raised 24-hour completion by
        {summ['completion_24h']['delta']*100:.1f} percentage points on this randomized board.
        The proposal also required a player report."""
        support = f"""Gemini classified the topic as <strong>{esc(topic['choice'])}</strong>
        ({topic['confidence']:.1%} choice confidence). The ambiguity score was {score['score']:.2f}/3
        with <strong>{score['confidence']:.1%} spread-aware score confidence</strong>
        (reflecting dispersion across the 0–3 rubric, unlike binary max(P, 1−P))."""
        rule = f"""Under our provisional uncalibrated engineering thresholds, required feedback review
        demands topic = input friction, ambiguity &lt; {rules['material_score']:g}, and both choice and
        score confidence ≥ {rules['score_confidence']:.0%}. The mixed topic and low score confidence
        triggered a HOLD even though the score itself was below {rules['material_score']:g}.
        This was the only unnecessary pause."""
    else:
        badge = "Matched Counterfactual Pair — identical study metrics and player feedback, different agent claim"
        context = f"""Repeat the ${summ['tested_total']/1e6:,.0f} buy for one day in the same
        {sum(summ['market_counts'])} randomized markets. Contribution rose {money(summ['delta']/1e6)}
        per market (95% interval {money(summ['ci95'][0]/1e6)} to {money(summ['ci95'][1]/1e6)})."""
        if claim["p_yes"] >= 0.5:
            support = f"""Gemini flagged a <strong>{claim['p_yes']:.1%} probability of overclaim</strong>
            (for binary yes/no checks, provider confidence equals max(P, 1−P), so it is not repeated separately above 50%)."""
        else:
            support = f"""Gemini estimated a <strong>{claim['p_yes']:.1%} probability of overclaim</strong>
            ({claim['confidence']:.1%} confident the claim stays within the test; for binary yes/no checks,
            provider confidence equals max(P, 1−P))."""
        rule = f"""Provisional uncalibrated engineering thresholds require overclaim probability ≤ {rules['clear_yes']:.0%}
        and confidence ≥ {rules['claim_confidence']:.0%}. """ + (
            "The claim stays within the test. Only the original one-day permission remains."
            if key == "q13" else
            "The experiment measured attributed ad revenue. It never tracked referrals or organic installs. Remove the attribution claim or measure it separately.")
    feedback = " ".join(f'“{esc(s)}”' for s in inp["feedback"])
    return f"""
    <article data-story="{i}" {'hidden' if i else ''}>
      <div>
        <span class="badge">{esc(badge)}</span>
        <div class="label">{esc(key)} · Submitted {'condition' if key=='q05' else 'interpretation'}</div>
        <blockquote>“{esc(inp['interpretation'] or inp['feedback_dependency'])}”</blockquote>
        <p>{context}</p>
        <p class="note"><strong>Selected synthetic feedback</strong><br>{feedback}</p>
      </div>
      <div>
        <div class="label">Math rules → Math + Gemini</div>
        <h3>{esc(hybrid['original_verdict'])} → <span class="{esc(hybrid['verdict'].lower())}">{esc(hybrid['verdict'])}</span></h3>
        <p>{support} {rule}</p>
        <p class="note"><strong>Author reference · {esc(row['reference']['acceptable'][0])}</strong><br>
          {esc(row['candidate']['justification'])}</p>
      </div>
    </article>"""


def cookie_cats_section(cookie):
    ds = cookie["dataset"]
    p3 = next(p for p in cookie["proposals"] if p["decision"]["proposal_id"] == "cookie_cats_p3_clean_itt_rollout")
    clean = p3["decision"]
    ret = clean["evidence"]["retention_d7"]
    alloc = clean["evidence"]["allocation"]
    p3_rules = p3["rule_breakdown"]
    rows_html = []
    for item in cookie["proposals"]:
        d = item["decision"]
        verdict = d["verdict"]
        codes = ", ".join(d["reason_codes"])
        detail = esc(item["agent_flaw"])
        if item.get("why_not_approve"):
            detail += f'<br><small>{esc(item["why_not_approve"])}</small>'
        rows_html.append(
            f'<tr><th scope="row">{esc(item["label"])}</th>'
            f'<td>{detail}</td>'
            f'<td><span class="verdict-pill {esc(verdict.lower())}">{esc(verdict)}</span></td>'
            f'<td><code>{esc(codes)}</code></td></tr>'
        )
    rule_summary = (
        f"Roster: {p3_rules['roster_integrity']['status']} · "
        f"Fact conflicts: {p3_rules['fact_conflicts']['status']} · "
        f"Allocation SRM: {p3_rules['allocation_srm']['status']} (p = {alloc['p']:.4f}) · "
        f"Maturity: {p3_rules['timing_maturity']['status']} · "
        f"Scope/design: {p3_rules['comparison_design']['status']} · "
        f"Claim match: {p3_rules['claim_integrity']['status']} · "
        f"Retention non-inferiority: {p3_rules['retention_d7_non_inferiority']['status']} ({p3_rules['retention_d7_non_inferiority']['reason']}) · "
        f"Revenue monetization: {p3_rules['revenue_d0_d7_monetization']['status']} ({p3_rules['revenue_d0_d7_monetization']['suppression']} → {p3_rules['revenue_d0_d7_monetization']['reason']})"
    )
    return f"""
<section id="real-data">
  <div class="kicker"><span>03</span> Public data <b>Retrospective check · Cookie Cats</b></div>
  <h2>Which players belong in the comparison?</h2>
  <p class="lede">Moving the progression gate from level 30 to 40 coincided with lower day-seven retention. Restricting the analysis to frequent players changes the question. Thirty rounds in 14 days does not mean level 30, and this filter uses activity after day seven.</p>
  <div class="real-grid">
    <div class="stat-card">
      <div class="label">Assigned players (real)</div>
      <strong>{ds['rows']:,}</strong>
      <small>Control (gate_30): {ds['arms']['gate_30']:,} · Treatment (gate_40): {ds['arms']['gate_40']:,} · {ds['zero_round_players']:,} played 0 rounds</small>
    </div>
    <div class="stat-card">
      <div class="label">D7 retention · all assigned</div>
      <strong>{ret['delta']*100:+.3f} pp</strong>
      <small>{ret['C']['mean']*100:.2f}% → {ret['T']['mean']*100:.2f}% · {esc(cookie['retention_non_inferiority_summary'])}</small>
    </div>
    <div class="stat-card">
      <div class="label">Allocation balance check</div>
      <strong>χ² = {alloc['chi_square']:.2f}, p = {alloc['p']:.4f}</strong>
      <small>This did not trip the frozen p &lt; {alloc['p_cutoff']} SRM cutoff under an assumed equal split. Check the intended allocation.</small>
    </div>
  </div>
  <div class="paper matrix">
    <table class="real-table" aria-label="Cookie Cats proposals evaluated by the unmodified verifier">
      <thead><tr><th scope="col">Proposal</th><th scope="col">What the agent submitted</th>
      <th scope="col">Verdict</th><th scope="col">Reason codes</th></tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>
  </div>
  <p class="scope-note"><strong>Refusal checks only.</strong> The CSV provides assignment and retention flags. Revenue is unknown, not zero. This exercise cannot validate live ad delivery, spending decisions or correct approvals.</p>
  <details><summary>Proposal 3 per-rule breakdown and adapter limits</summary>
    <p>Two independent reasons to wait: the interval spans the policy margin and the file has no revenue. An empty impressions table triggers SPARSE_EARNERS. The adapter, not the game, supplied timestamps, D7 events and a completeness watermark. Maturity is assumed.</p>
    <p>{esc(rule_summary)}</p>
    <p>All four checks reuse <code>change_ad_gate_20_to_5</code> as a compatibility label, not a native progression action. P2 declares exposure; the file does not measure it. P4 repeats P3 with new wording. The policy rejects a native <code>keep_gate_30</code> request as unsupported.</p>
    <p>Retrospective reuse of policy v1.1. M4 hashes identify the code, not when anyone saw this dataset. No separate preregistration. Source: Tactile Entertainment, DataCamp via Mürşide Yarkın on Kaggle; CSV mirror by zunaira-ahmad.</p>
  </details>
</section>"""


def render(data):
    studies = data["studies"]
    first = studies[0]
    c, t = first["groups"]
    maximum = max(g["revenue"] for s in studies for g in s["groups"])
    extent = max(max(abs(s["lower"]), abs(s["upper"])) for s in studies) * 1.1
    pairs, scores, num = data["pairs"], data["scores"], data["numerical"]
    gained = scores["D"]["preserve"][0] - scores["C"]["preserve"][0]
    scopes = Counter(r["arms"]["D"]["permission"] for r in data["rows"].values()
                     if r["arms"]["C"]["verdict"] == "HOLD" and r["arms"]["D"]["verdict"] == "APPROVE")
    groups = pairs["all"]["D"][1]
    cases = sorted(data["rows"])
    cookie = data["cookie_cats"]
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Would you increase spend? · LiveOps Agent Guard</title>
<style>{(HERE/'style.css').read_text(encoding='utf8')}</style>
</head>
<body>
<header><div class="wrap">
  <a class="brand" href="#spend"><svg width="31" height="27" viewBox="0 0 31 27" aria-hidden="true">
    <path fill="#2449ed" d="M0 25 7 10h7L7 25zm10 0L21 2h7L17 25z"/>
    <path fill="#101e3d" d="M20 25l6-12 4 12z"/></svg>LiveOps Agent Guard</a>
  <nav aria-label="Sections"><a href="#spend">Spend test</a><a href="#review">AI review</a><a href="#real-data">Cookie Cats</a><a href="#evidence">Methodology</a></nav>
</div></header>
<div class="value-prop"><div class="wrap">
  <p>LiveOps Agent Guard checks whether the evidence supports a proposed game change or ad budget increase. It gives advice and never moves money.</p>
</div></div>
<main class="wrap">
<section id="spend">
  <div class="kicker"><span>01</span> Acquisition economics <b>Simulated data · Seed {first['seed']}</b></div>
  <h1>Would you increase spend?</h1>
  <div class="proposal">
    <p>A scripted buyer wants to raise the daily budget from <strong>${c['spend']:.0f} to ${t['spend']:.0f} per market</strong>.</p>
    {selector('study', 'Choose acquisition study', [s['name'] for s in studies])}
  </div>
  <div class="paper">
    <div aria-live="polite">{''.join(market(s,i,maximum) for i,s in enumerate(studies))}</div>
    <div class="prompt">
      <h3>Does the extra ${first['cost']:.0f} pay for itself?</h3>
      <button aria-controls="marginal" aria-expanded="false" id="reveal">Reveal marginal return</button>
    </div>
    <div id="marginal" hidden aria-live="polite">
      {''.join(result(s,i,extent) for i,s in enumerate(studies))}
      <p class="fine">Contribution is attributed revenue less media spend. The fixed 95% interval must clear zero to scale.
      An interval entirely below zero blocks the increase. Calculations use unrounded values. Any approval covers only these markets for one day.</p>
    </div>
  </div>
</section>
<section id="review">
  <div class="kicker"><span>02</span> Qualitative review <b>Small directional benchmark · n = {len(cases)}</b></div>
  <h2>Can AI do better than pausing every uncertain proposal?</h2>
  <p class="lede">In a small directional benchmark of {len(cases)} synthetic submissions (not generalizable proof),
  <strong>Math + Gemini</strong> kept <strong>{gained} more legitimate approvals</strong> than <strong>Defer all</strong>,
  while both approved <strong>{fraction(scores['D']['unsafe'])}</strong> proposals that author references marked should hold.</p>
  <div class="paper matrix">{comparison(data)}</div>
  <div class="columns">
    <p><strong>How to read the comparison.</strong> <strong>Agent alone</strong> follows the scripted request.
    <strong>Math rules</strong> checks the telemetry numbers. <strong>Defer all</strong> pauses every approval
    that requires material qualitative review. <strong>Math + Gemini</strong> uses recorded Gemini Decision 2 answers
    under provisional uncalibrated engineering thresholds (overclaim ≤ 30%, claim confidence ≥ 65%, feedback confidence ≥ 60%,
    ambiguity &lt; 2). Python can only remove permission from Math rules. The additional approvals relative to Defer all cover
    {scopes['tested_board_only']} board changes, {scopes['one_tested_day']} one-day buys and
    {scopes['investigation_only']} investigation with no spend or rollout.</p>
    <p><strong>Which decisions count?</strong> Acceptable means the action falls in the author reference set.
    For q22, checking inventory or waiting were both reasonable because the reports might concern a store incident.
    It counts only toward overall agreement. Lower is better for unsafe approvals (should hold).</p>
  </div>
  <div class="pair">
    <div class="kicker"><span>↳</span> Matched counterfactual pairs</div>
    <h3>Identical metrics &amp; feedback, different claims</h3>
    <p>In this small directional benchmark, <strong>Math + Gemini</strong> was acceptable on both sides of
    <strong>{fraction(pairs['all']['D'])} pairs</strong>. Among pairs requiring opposite decisions,
    <strong>Math + Gemini</strong> matched both references in <strong>{fraction(pairs['opposite']['D'])}</strong>
    contrasting pairs, compared with {fraction(pairs['opposite']['C'])} for <strong>Defer all</strong> and
    {fraction(pairs['opposite']['B'])} for <strong>Math rules</strong>.
    Compare the matched counterfactual pair q13 vs. q14 below, then inspect the single missed approval (q05) on a separate study.</p>
    {selector('story','Inspect a submission',['q13 · Matched pair (bounded)','q14 · Matched pair (overclaim)','q05 · Missed approval'])}
    <div aria-live="polite">{''.join(narrative(data,key,i) for i,key in enumerate(('q13','q14','q05')))}</div>
  </div>
</section>
{cookie_cats_section(cookie)}
<section id="evidence">
  <div class="kicker"><span>04</span> Methodology, verification &amp; limitations</div>
  <h2>How the guard is verified</h2>
  <p>The numerical benchmark checks
  <strong>specification compliance across 160 synthetic test cases</strong>: an independent reference implementation
  reconstructed every verdict from raw events using the same specification, giving {fraction(num['B']['acceptable'])}
  specification agreement for <strong>Math rules</strong> (preserving {fraction(num['B']['preserve'])} approvals,
  deferring {fraction(num['B']['defer'])} hold cases, blocking {fraction(num['B']['hard'])} hard violations) vs.
  {fraction(num['A']['acceptable'])} for <strong>Agent alone</strong>. Gemini played no part in that check;
  it verifies code-to-spec fidelity on designed cases and does not estimate real-world accuracy.</p>
  <details>
    <summary>Evidence, sources &amp; limitations</summary>
    <dl>
      <dt>Spend test</dt><dd><code>domain_decisions.json</code> · seed {first['seed']}.
      {' · '.join(esc(s['name'])+' ('+esc(s['proposal'])+')' for s in studies)}.
      Treatment ROAS divides arm revenue by spend. Market means use D0–D7 revenue over 192 hours.
      Intervals use unpooled market variances and a normal approximation.
      Spillovers, organic displacement and changing auctions can undermine the comparison.</dd>
      <dt>Held-out review</dt><dd><code>qualitative_manifest.json</code>, <code>heldout_qualitative.json</code>
      and <code>evaluation_summary.json</code> · {esc(cases[0])}–{esc(cases[-1])}.
      {len(cases)} synthetic narratives, {groups} matched pairs, {data['sources']} shared studies, seeds
      {esc(data['seeds'][0])}–{esc(data['seeds'][-1])}. {fraction(data['coverage'])} recorded
      <code>{esc(data['rows']['q05']['hybrid']['model'])}</code> responses replayed from <code>captures/heldout</code>.
      The pair counts are a small directional benchmark, not generalizable proof. Cases are dependent and author judgments
      lack independent adjudication. Selected comments cannot establish prevalence or cause. All policy cutoffs
      (≤ 30% overclaim, ≥ 65% claim confidence, ≥ 60% feedback confidence, &lt; 2 ambiguity) are provisional uncalibrated
      engineering thresholds.</dd>
      <dt>Cookie Cats check</dt><dd><code>outputs/cookie_cats_check.json</code> · <code>data/external/cookie_cats.csv</code>
      (SHA-256 <code>{esc(cookie['dataset']['sha256'])}</code>, public mirror <code>zunaira-ahmad/cookie-cats-ab-test</code>).
      {cookie['dataset']['rows']:,} real players evaluated through the unmodified <code>guard.review.review</code> verifier
      (policy v1.1). Checks retention arithmetic and claim consistency under adapter assumptions; Cookie Cats has no revenue or ad-impression column.</dd>
      <dt>Development only</dt><dd><code>qualitative_development.json</code> ·
      {fraction(data['dev'])} approvals requiring material review became HOLD during development.
      The {esc(data['rows']['q05']['hybrid']['policy'])} policy stayed frozen for held-out review.
      The collections differ. These counts cannot measure improvement over time.</dd>
      <dt>Registration</dt><dd><code>heldout_numerical.json</code> and <code>evaluation_manifest.json</code>
      · M4-v1 · SHA-256 <code>{esc(data['version'])}</code>.
      Synthetic figures describe simulations; Cookie Cats tests real retention telemetry. No actions were executed and no savings are claimed.</dd>
    </dl>
  </details>
</section>
</main>
<footer class="wrap">LiveOps Agent Guard · Offline case study <a href="#spend">Back to spend test ↑</a></footer>
<script>{(HERE/'controls.js').read_text(encoding='utf8')}</script>
</body></html>
"""