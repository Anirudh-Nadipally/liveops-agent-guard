-- The assignment is the unit. Tap indicators describe attempts, not latent intent.
WITH roster AS (
    SELECT game_id, player_id, assigned_at, arm FROM assignments
    WHERE game_id=$game AND experiment_id=$key AND assigned_at <= $now
), ordered AS (
    SELECT *, lag(success) OVER (PARTITION BY player_id ORDER BY occurred_at,tap_id) AS previous_hit
    FROM taps JOIN roster USING(game_id,player_id)
    WHERE received_at <= $now AND occurred_at>=assigned_at AND occurred_at<assigned_at+INTERVAL 24 HOUR
), attempts AS (
    SELECT player_id, count(*) AS attempts, count(*) FILTER (NOT previous_hit) AS retries, count(*) FILTER (NOT success) AS errors,
           count(*) FILTER (NOT success AND width_px IS NOT NULL AND distance_px IS NOT NULL) AS measured_errors,
           count(*) FILTER (NOT success AND distance_px::BIGINT*$den <= width_px*$num) AS near,
           sum(heart_lost) AS hearts, sum(offer::INT) AS offers, sum(viewed::INT) AS views,
           sum(success::INT) AS steps, sum(density) AS density_total,
           count(*) FILTER (width_px<=480) AS compact_taps
    FROM ordered GROUP BY player_id
), followup AS (
    SELECT player_id,
           bool_or(completed AND occurred_at<assigned_at+INTERVAL 24 HOUR) AS cleared,
           bool_or(occurred_at>=assigned_at+INTERVAL 24 HOUR) AS subsequent
    FROM level_events JOIN roster USING(game_id,player_id)
    WHERE received_at <= $now AND occurred_at>=assigned_at AND occurred_at<assigned_at+INTERVAL 48 HOUR
    GROUP BY player_id
)
SELECT arm, player_id, coalesce(cleared,false)::INT, coalesce(subsequent,false)::INT,
       attempts.* EXCLUDE(player_id)
FROM roster LEFT JOIN attempts USING(player_id) LEFT JOIN followup USING(player_id)
ORDER BY arm,player_id
