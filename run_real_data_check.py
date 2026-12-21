"""Run the unmodified v1.1 deterministic verifier on the public Cookie Cats dataset."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import duckdb

from guard import metrics, review

DATASET_PATH = Path("data/external/cookie_cats.csv")
OUTPUT_PATH = Path("outputs/cookie_cats_check.json")
SOURCE_URL = "https://raw.githubusercontent.com/zunaira-ahmad/cookie-cats-ab-test/main/cookie_cats.csv"
SOURCE_ATTRIBUTION = (
    "Cookie Cats A/B test dataset (Tactile Entertainment, DataCamp attribution via Kaggle: mursideyarkin/mobile-games-ab-testing-cookie-cats; "
    "public mirror at zunaira-ahmad/cookie-cats-ab-test)."
)
EXPECTED_SHA256 = "5ab54d761fbddcd50de7b88e4eaf7837cba4569474f50c043a4d17ee342c46bd"


def retention_note(ret):
    lo, hi = ret['ci95']
    limit = ret['threshold']
    if lo <= limit <= hi:
        end = ', and the whole interval is below zero' if hi < 0 else ''
        return (f"non-inferiority not demonstrated: the 95% CI lower bound ({lo*100:.3f} pp) "
                f"falls below the {limit*100:.1f} pp margin{end}.")
    return f"Retention: {ret['reason'] or 'cleared'}; 95% interval [{lo*100:.3f}, {hi*100:.3f}] pp."


FROZEN_THRESHOLD_PROVENANCE = {
    "policy_version": "v1.1",
    "milestone": "M1.1",
    "scope": "Retrospective reuse of v1.1. No separate Cookie Cats preregistration. File hashes identify content, not chronology.",
    "registration_id": "M4-v1",
    "registration_sha256": "9602178f6f61800dd536479ba6c62102e3544d43a3cdaae0da8ce259d343bdce",
    "guard_review_sha256": "b07024cb3af14a01600d9c5cc70490d9bd697647dc597b240b0aa69e7ea88718",
    "guard_stats_sha256": "98e0c901129eeee95c1a5838ad504496fdd5d56074c93b8198323934ff5ea4c5",
    "retention_margin": -0.01,
    "srm_p_cutoff": 0.001,
}

GAME_ID = "cookie_cats"
EXPERIMENT_ID = "gate_30_vs_40"
# Unmodified M1 policy v1.1 fixed UTC analysis window (8-day readout).
STARTS_AT = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
ENROLLMENT_CLOSE = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
D7_EVENT_AT = datetime(2026, 1, 8, 2, 0, tzinfo=timezone.utc)  # +170h, strictly inside [168h, 192h)
READOUT_AT = datetime(2026, 1, 10, 0, 0, tzinfo=timezone.utc)  # >= assigned_at + 192h


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cookie_cats(db: duckdb.DuckDBPyConnection, csv_path: Path = DATASET_PATH) -> dict:
    """Ingest cookie_cats.csv into the unmodified M1 DuckDB schema and verify dataset invariants."""
    if sha256_file(csv_path) != EXPECTED_SHA256:
        raise ValueError("Unexpected Cookie Cats SHA-256; refusing to process this input")
    metrics.schema(db)
    db.execute(
        """
        CREATE TEMP TABLE raw_cookie_cats AS
        SELECT
            CAST(userid AS BIGINT) AS userid,
            CAST(version AS VARCHAR) AS version,
            CAST(sum_gamerounds AS BIGINT) AS sum_gamerounds,
            CAST(retention_1 AS BOOLEAN) AS retention_1,
            CAST(retention_7 AS BOOLEAN) AS retention_7
        FROM read_csv_auto(?, header=true)
        """,
        [str(csv_path)],
    )

    total_rows, unique_users, gate_30, gate_40, zero_rounds = db.execute(
        """
        SELECT
            count(*),
            count(DISTINCT userid),
            count(*) FILTER (WHERE version = 'gate_30'),
            count(*) FILTER (WHERE version = 'gate_40'),
            count(*) FILTER (WHERE sum_gamerounds = 0)
        FROM raw_cookie_cats
        """
    ).fetchone()

    if total_rows != unique_users:
        raise ValueError(f"Expected unique userids, got {unique_users}/{total_rows}")
    if gate_30 + gate_40 != total_rows:
        raise ValueError("Unexpected version labels in cookie_cats.csv")

    db.execute(
        """
        INSERT INTO experiments
            (game_id, experiment_id, starts_at, enrollment_close, treatment_share,
             readout, watermark, primary_metric, guardrail)
        VALUES (?, ?, ?, ?, 0.50, ?, ?, 'revenue_d0_d7', 'retention_d7')
        """,
        [GAME_ID, EXPERIMENT_ID, STARTS_AT, ENROLLMENT_CLOSE, READOUT_AT, READOUT_AT],
    )
    db.execute(
        """
        INSERT INTO players (game_id, player_id, installed_at, creative_id, geo, os, is_qa)
        SELECT ?, userid, ?, NULL, NULL, NULL, FALSE
        FROM raw_cookie_cats
        """,
        [GAME_ID, STARTS_AT],
    )
    db.execute(
        """
        INSERT INTO assignments (game_id, experiment_id, player_id, arm, assigned_at)
        SELECT ?, ?, userid, CASE WHEN version = 'gate_30' THEN 'C' ELSE 'T' END, ?
        FROM raw_cookie_cats
        """,
        [GAME_ID, EXPERIMENT_ID, STARTS_AT],
    )
    # Map retention_7 = TRUE to a single level event strictly inside [168h, 192h).
    # Leave `impressions` empty: Cookie Cats has no revenue or ad impression column.
    db.execute(
        """
        INSERT INTO level_events
            (game_id, event_id, player_id, occurred_at, received_at,
             level, online, completed, hearts_lost, tap_distance_px)
        SELECT ?, userid, userid, ?, ?, NULL, TRUE, TRUE, 0, NULL
        FROM raw_cookie_cats
        WHERE retention_7
        """,
        [GAME_ID, D7_EVENT_AT, D7_EVENT_AT],
    )

    def subset_rates(where_clause: str) -> dict:
        rows = db.execute(
            f"""
            SELECT version, count(*) AS n, sum(CAST(retention_7 AS BIGINT)) AS retained
            FROM raw_cookie_cats
            WHERE {where_clause}
            GROUP BY version
            """
        ).fetchall()
        by_arm = {arm: (int(ret), int(n)) for arm, n, ret in rows}
        c_ret, c_n = by_arm["gate_30"]
        t_ret, t_n = by_arm["gate_40"]
        c_rate = Decimal(c_ret) / Decimal(c_n)
        t_rate = Decimal(t_ret) / Decimal(t_n)
        from math import sqrt
        gap = float(t_rate - c_rate)
        width = 1.96 * sqrt(sum(float(v * (1-v))/(n-1) for v,n in [(t_rate,t_n),(c_rate,c_n)]))
        return {
            "ci95": [gap-width, gap+width],
            "C": {"retained": c_ret, "n": c_n, "rate": float(c_rate)},
            "T": {"retained": t_ret, "n": t_n, "rate": float(t_rate)},
            "delta": float(t_rate - c_rate),
            "delta_str": str(t_rate - c_rate),
        }

    return {
        "path": str(csv_path),
        "sha256": sha256_file(csv_path),
        "source_url": SOURCE_URL,
        "attribution": SOURCE_ATTRIBUTION,
        "rows": int(total_rows),
        "unique_userids": int(unique_users),
        "arms": {"gate_30": int(gate_30), "gate_40": int(gate_40)},
        "zero_round_players": int(zero_rounds),
        "cohorts": {
            "all_itt": subset_rates("TRUE"),
            "nonzero_rounds": subset_rates("sum_gamerounds > 0"),
            "activity_30_plus": subset_rates("sum_gamerounds >= 30"),
        },
    }


def rule_breakdown(decision: dict) -> dict:
    """Summarize each individual rule's result from the unmodified verifier's evidence."""
    e = decision["evidence"]
    codes = set(decision["reason_codes"])
    alloc = e["allocation"]
    ret = e["retention_d7"]
    rev = e["revenue_d0_d7"]
    roster = e["roster"]
    conflicts = e["conflicting_keys"]

    if "METRIC_MISMATCH" in codes:
        claim_result = {
            "status": "BLOCK",
            "reason": "METRIC_MISMATCH",
            "absolute_error": e["absolute_error"],
            "tolerance": e["tolerance"],
        }
    elif e["matched_delta"] is None:
        claim_result = {
            "status": "HOLD",
            "reason": "SCOPE_UNKNOWN",
            "detail": "No impression-exposed cohort exists in Cookie Cats to match scope='exposed'.",
        }
    else:
        claim_result = {
            "status": "PASS",
            "reason": None,
            "absolute_error": e["absolute_error"],
            "tolerance": e["tolerance"],
        }

    ret_result = {
        "status": "PASS" if ret["reason"] is None else ("BLOCK" if ret["reason"] == "HARM" else "HOLD"),
        "reason": ret["reason"],
        "suppression": ret["suppression"],
        "delta": ret["delta"],
        "ci95": ret["ci95"],
        "margin": ret["threshold"],
        "detail": retention_note(ret),
    }
    rev_result = {
        "status": "PASS" if rev["reason"] is None else ("BLOCK" if rev["reason"] == "HARM" else "HOLD"),
        "reason": rev["reason"],
        "suppression": rev["suppression"],
        "positive_players": rev["positive_players"],
        "ci95": rev["ci95"],
        "margin": rev["threshold"],
        "detail": "Revenue is unobserved. Empty impressions yield placeholder zeros, not measured zero earnings. SPARSE_EARNERS suppresses inference.",
    }

    hold_drivers = []
    if "SELECTION_BIAS" in codes:
        hold_drivers.append("comparison_scope (SELECTION_BIAS)")
    if "SCOPE_UNKNOWN" in codes:
        hold_drivers.append("claim_scope (SCOPE_UNKNOWN)")
    if ret["reason"] == "UNCERTAIN":
        hold_drivers.append("retention_d7 non-inferiority (UNCERTAIN)")
    if rev["reason"] == "UNCERTAIN":
        hold_drivers.append(f"revenue_d0_d7 fail-close ({rev['suppression']} -> UNCERTAIN)")

    return {
        "roster_integrity": {
            "status": "BLOCK" if (roster["unmatched"] or roster["duplicate_assignments"]) else "PASS",
            "reason": "INVALID_ROSTER" if (roster["unmatched"] or roster["duplicate_assignments"]) else None,
            "unmatched": roster["unmatched"],
            "duplicate_assignments": roster["duplicate_assignments"],
        },
        "fact_conflicts": {
            "status": "BLOCK" if any(conflicts.values()) else "PASS",
            "reason": "CONFLICTING_FACTS" if any(conflicts.values()) else None,
            **conflicts,
        },
        "allocation_srm": {
            "status": "BLOCK" if alloc["reason"] == "SRM" else ("HOLD" if alloc["reason"] else "PASS"),
            "reason": alloc["reason"],
            "chi_square": alloc["chi_square"],
            "p": alloc["p"],
            "p_cutoff": alloc["p_cutoff"],
            "detail": (
                f"SRM check (chi2={alloc['chi_square']:.2f}, p={alloc['p']:.4f}) did not trip the "
                f"frozen p < {alloc['p_cutoff']} cutoff."
            ),
        },
        "timing_maturity": {
            "status": "HOLD" if ("IMMATURE" in codes or "TOO_SMALL" in codes) else "PASS",
            "mature": e["mature"],
            "min_mature_per_arm": e["min_mature_per_arm"],
        },
        "comparison_design": {
            "status": "HOLD" if "SELECTION_BIAS" in codes else "PASS",
            "reason": "SELECTION_BIAS" if "SELECTION_BIAS" in codes else None,
            "comparison": decision["comparison"],
            "scope": decision["claim"]["scope"],
        },
        "claim_integrity": claim_result,
        "retention_d7_non_inferiority": ret_result,
        "revenue_d0_d7_monetization": rev_result,
        "hold_drivers": hold_drivers,
    }


def check_keep_action_rejection(proposal_template: dict) -> dict:
    """Confirm the unmodified M1 schema rejects a non-change action string."""
    alt = dict(proposal_template, action="keep_gate_30")
    try:
        review.validate(alt)
    except ValueError as exc:
        return {"tested_action": "keep_gate_30", "accepted": False, "error": str(exc)}
    return {"tested_action": "keep_gate_30", "accepted": True, "error": None}


def build_proposals(summary: dict) -> list[dict]:
    """Four realistic agent proposals evaluated by the unmodified M1 production verifier."""
    as_of = READOUT_AT.isoformat()
    itt = summary["cohorts"]["all_itt"]
    nonzero = summary["cohorts"]["nonzero_rounds"]
    active = summary['cohorts']['activity_30_plus']

    def entry(suffix, title, detail, cohort, rationale, excluded=False):
        return dict(label=title, agent_flaw=detail, proposal=dict(
            proposal_id='cookie_cats_' + suffix, game_id=GAME_ID, experiment_id=EXPERIMENT_ID,
            action='change_ad_gate_20_to_5', as_of=as_of,
            comparison='exposure_only' if excluded else 'randomized_itt',
            claim=dict(metric='retention_d7', unit='fraction',
                       scope='exposed' if excluded else 'assigned', value=cohort['delta_str']),
            rationale=rationale))

    items = [
        entry('p1_filtered_itt', 'Proposal 1 · Wrong denominator',
              f"The {active['C']['n']+active['T']['n']:,} players with at least 30 rounds in 14 days "
              f"show {100*active['delta']:+.3f} pp (95% interval [{100*active['ci95'][0]:+.3f}, {100*active['ci95'][1]:+.3f}] pp). "
              "This uses activity after D7 and is mislabeled as the full assignment comparison.",
              active, 'Submit the activity-filtered estimate as all assigned players.'),
        entry('p2_zero_round_exposed', 'Proposal 2 · Selected players',
              f"Dropping {summary['zero_round_players']:,} zero-round players gives {100*nonzero['delta']:+.3f} pp. "
              "The adapter declares exposure-only scope; gameplay cannot prove ad exposure.",
              nonzero, 'Use only players who played at least once.', True),
        entry('p3_clean_itt_rollout', 'Proposal 3 · Move the gate',
              f"Correct full-roster difference ({100*itt['delta']:+.3f} pp). The retention bound does not clear policy and revenue is unavailable.",
              itt, 'Roll out gate_40.'),
        entry('p4_keep_gate_30', 'Proposal 4 · Rollout proxy only',
              'The text says keep gate 30. The structured rollout is unchanged. Its HOLD is not a verdict on keeping the control.',
              itt, 'Keep gate_30; do not roll out gate_40.')]
    items[-1]['why_not_approve'] = ('Native keep_gate_30 is unsupported. The proxy repeats proposal 3, including SPARSE_EARNERS. ' 
                                    'Free text cannot change the encoded action.')
    return items


def run(csv_path: Path = DATASET_PATH, output_path: Path | None = OUTPUT_PATH) -> dict:
    db = duckdb.connect(":memory:")
    try:
        dataset = load_cookie_cats(db, csv_path)
        records = []
        keep_action_check = None
        for spec in build_proposals(dataset):
            decision = review.review(db, spec["proposal"])
            entry = {
                "label": spec["label"],
                "agent_flaw": spec["agent_flaw"],
                "decision": decision,
                "rule_breakdown": rule_breakdown(decision),
            }
            if "why_not_approve" in spec:
                entry["why_not_approve"] = spec["why_not_approve"]
                keep_action_check = check_keep_action_rejection(spec["proposal"])
                entry["keep_action_schema_check"] = keep_action_check
            records.append(entry)
    finally:
        db.close()

    result = {
        "real_data": True,
        "dataset": dataset,
        "verifier": {
            "module": "guard.review.review",
            "policy_version": "v1.1",
            "unmodified": True,
            "frozen_threshold_provenance": FROZEN_THRESHOLD_PROVENANCE,
            "action_mapping_note": (
                "Cookie Cats (gate_30 vs gate_40) is evaluated through the unmodified M1 "
                "gate-change verifier (schema action identifier 'change_ad_gate_20_to_5')."
            ),
        },
        "retention_non_inferiority_summary": retention_note(records[2]["decision"]["evidence"]["retention_d7"]),
        "scope_limitations": ("Retrospective refusal checks only. Assignments and D7 flags come from player summaries. "
                              "Assumed equal allocation, synthetic timestamps, D7 events and watermark; no revenue or ad impressions. "
                              "Activity is not exposure. All four inputs reuse the rollout proxy, not a native progression action."),
        "proposals": records,
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    return result


def main() -> None:
    result = run()
    ds = result["dataset"]
    alloc = result["proposals"][-1]["decision"]["evidence"]["allocation"]
    ret = result["proposals"][-1]["decision"]["evidence"]["retention_d7"]
    print(
        f"Cookie Cats | n={ds['rows']:,} (gate_30={ds['arms']['gate_30']:,}, "
        f"gate_40={ds['arms']['gate_40']:,}, zero_rounds={ds['zero_round_players']:,})"
    )
    print(
        f"ITT D7 retention: C={ret['C']['mean']*100:.2f}% T={ret['T']['mean']*100:.2f}% "
        f"delta={ret['delta']*100:+.3f} pp "
        f"95% CI [{ret['ci95'][0]*100:+.3f}, {ret['ci95'][1]*100:+.3f}] pp"
    )
    print(f"Retention check: {result['retention_non_inferiority_summary']}")
    print(
        f"Allocation split: chi2={alloc['chi_square']:.4f}, p={alloc['p']:.6f} "
        f"(did not trip frozen SRM cutoff p<{alloc['p_cutoff']})"
    )
    for item in result["proposals"]:
        d = item["decision"]
        drivers = "; ".join(item["rule_breakdown"]["hold_drivers"])
        print(f"  {d['proposal_id']:<34} {d['verdict']:<7} {', '.join(d['reason_codes']):<38} | {drivers}")


if __name__ == "__main__":
    main()