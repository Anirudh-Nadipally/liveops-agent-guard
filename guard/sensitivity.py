"""Paired synthetic sensitivity analysis, descriptive only at the fixed readout."""
import duckdb

from .simulate import EARLY_LOOK, READOUT, Settings, simulate


def _summarize(db):
    # One complete synthetic experiment per connection. Pre-aggregate each fact
    # by install. Early receipts are partial and share the fixed roster.
    rows = db.execute("""
        WITH ads AS (
            SELECT game_id, player_id, count(*) AS impressions, sum(revenue_micros) AS micros,
                   sum(revenue_micros) FILTER (received_at <= $early) AS early_receipts,
                   sum(revenue_micros) FILTER (occurred_at < assigned_at + INTERVAL 24 HOUR) AS d0
            FROM impressions JOIN assignments USING (game_id,player_id)
            WHERE received_at <= $readout AND occurred_at >= assigned_at
              AND occurred_at < assigned_at + INTERVAL 192 HOUR
            GROUP BY game_id, player_id
        ), play AS (
            SELECT game_id, player_id, count(*) FILTER (occurred_at < assigned_at + INTERVAL 168 HOUR) AS levels,
                   bool_or(occurred_at >= assigned_at + INTERVAL 168 HOUR) AS returned
            FROM level_events JOIN assignments USING (game_id,player_id)
            WHERE received_at <= $readout AND occurred_at >= assigned_at
              AND occurred_at < assigned_at + INTERVAL 192 HOUR
            GROUP BY game_id, player_id
        )
        SELECT arm, count(*), count(ads.player_id), sum(impressions), sum(micros),
               coalesce(sum(d0),0), coalesce(sum(early_receipts),0), sum(levels), count(*) FILTER (returned)
        FROM assignments LEFT JOIN ads USING (game_id, player_id) LEFT JOIN play USING (game_id, player_id)
        GROUP BY arm ORDER BY arm
    """, {"readout": READOUT, "early": EARLY_LOOK}).fetchall()
    return {arm: dict(n=n, exposed=exposed, impressions=ads, micros=money, d0_micros=d0,
                      early_receipts_micros=early, pre_d7_levels=levels, returned=returned)
            for arm, n, exposed, ads, money, d0, early, levels, returned in rows}


def sensitivity(seed):
    results = []
    # Common player draws across regimes isolate the effect of one synthetic parameter.
    for probability in (0, .1, .5):
        with duckdb.connect(config={"threads": 4}) as db:
            simulate(db, seed, "paired", Settings(early_exit=probability))
            arms = _summarize(db)
        c, t = arms["C"], arms["T"]

        def contrast(field, denominator="n"):
            return t[field] / t[denominator] - c[field] / c[denominator]

        d0 = contrast("d0_micros")
        itt = contrast("micros")
        results.append(dict(
            synthetic=True, seed=seed, early_exit=probability, arms=arms,
            early_as_of=EARLY_LOOK.isoformat(), readout=READOUT.isoformat(),
            early_receipts_delta=contrast("early_receipts_micros"),
            revenue_unit="usd_micros_per_player", d0_delta=d0, later_delta=itt - d0, itt_delta=itt,
            exposed_delta=contrast("micros", "exposed"), retention_delta=contrast("returned"),
        ))
    return results
