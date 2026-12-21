-- One frozen assignment per player, validated before review. All times UTC.
WITH roster AS (
    SELECT game_id, player_id, arm, assigned_at,
           assigned_at + INTERVAL 192 HOUR AS window_end
    FROM assignments
    WHERE game_id = $game AND experiment_id = $experiment AND assigned_at <= $as_of
), ads AS (
    -- One sum per install with impressions. Exact duplicate deliveries count once.
    SELECT player_id, sum(revenue_micros) AS micros, count(*) AS impressions
    FROM (SELECT DISTINCT * FROM impressions WHERE game_id = $game AND received_at <= $as_of)
    JOIN roster USING (game_id, player_id)
    WHERE occurred_at >= assigned_at AND occurred_at < window_end
    GROUP BY player_id
), returns AS (
    -- Any D7 level, including offline and unsuccessful attempts.
    SELECT DISTINCT player_id
    FROM level_events JOIN roster USING (game_id, player_id)
    WHERE game_id = $game AND received_at <= $as_of
      AND occurred_at >= assigned_at + INTERVAL 168 HOUR AND occurred_at < window_end
)
SELECT arm, r.player_id,
       IF(mature, coalesce(ads.micros, 0), NULL) AS revenue_micros,
       IF(mature, (d.player_id IS NOT NULL)::INT, NULL) AS retained,
       IF(mature, coalesce(ads.impressions, 0), NULL) AS impressions
FROM (SELECT *, window_end <= $watermark AND window_end <= $as_of AS mature FROM roster) r
LEFT JOIN ads USING (player_id)
LEFT JOIN returns d USING (player_id)
ORDER BY arm, r.player_id
