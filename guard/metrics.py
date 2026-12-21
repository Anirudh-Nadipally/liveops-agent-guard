from pathlib import Path


def schema(db):
    db.execute(Path(__file__).with_name("schema.sql").read_text())


def outcomes(db, game, experiment, as_of, watermark):
    """One row per assigned install. Incomplete windows have no final outcomes."""
    return db.execute(Path(__file__).with_name("outcomes.sql").read_text(), {
        "game": game, "experiment": experiment, "as_of": as_of, "watermark": watermark,
    }).fetchall()


def roster(db, game, experiment, as_of, start, close):
    # M1 eligibility is every non-QA install in the enrollment window.
    return db.execute("""
        WITH eligible AS (
            SELECT player_id, installed_at FROM players
            WHERE game_id = $game AND NOT is_qa AND installed_at <= $as_of
              AND installed_at >= $start AND installed_at < $close
        ), assigned AS (
            SELECT player_id, assigned_at, arm FROM assignments
            WHERE game_id = $game AND experiment_id = $experiment AND assigned_at <= $as_of
        )
        SELECT count(*) FILTER (arm='C'), count(*) FILTER (arm='T'), max(assigned_at)::VARCHAR,
               count(*) FILTER (installed_at IS DISTINCT FROM assigned_at),
               count(arm) - count(DISTINCT assigned.player_id)
        FROM eligible FULL JOIN assigned USING (player_id)
    """, dict(game=game, experiment=experiment, as_of=as_of, start=start, close=close)).fetchone()


def conflicts(db, game, experiment, as_of):
    # Check only visible deliveries. Catch a key reused across players even
    # if only one of those players belongs to the experiment.
    result = {}
    for table, key in (("impressions", "impression_id"), ("level_events", "event_id")):
        result[table] = db.execute(f"""
            WITH seen AS (
                SELECT DISTINCT * FROM {table}
                WHERE game_id = $game AND received_at <= $as_of
            ), collisions AS (
                SELECT {key} FROM seen GROUP BY {key} HAVING count(*) > 1
            )
            SELECT count(DISTINCT {key})
            FROM seen JOIN collisions USING ({key})
            JOIN assignments USING (game_id, player_id)
            WHERE experiment_id = $experiment AND assigned_at <= $as_of
              AND occurred_at >= assigned_at AND occurred_at < assigned_at + INTERVAL 192 HOUR
        """, dict(game=game, experiment=experiment, as_of=as_of)).fetchone()[0]
    return result
