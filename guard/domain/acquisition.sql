-- One row per media cell. No spend appears in either player fact aggregation.
WITH cohort AS (
    SELECT * FROM spend WHERE game_id=$game AND study_id=$study AND received_at <= $now
), links AS (
    SELECT *, count(*) OVER (PARTITION BY game_id, player_id) AS copies
    FROM attribution WHERE game_id=$game AND received_at <= $now
), installs AS (
    SELECT p.player_id, p.game_id, p.installed_at AS ts, l.cohort_id, l.copies,
           p.creative_id != c.creative_id OR p.geo != c.geo OR p.is_qa
             OR p.installed_at::DATE != c.acquired AS invalid,
           l.tutorial_received_at <= $now AND l.tutorial_at >= p.installed_at
             AND l.tutorial_at < p.installed_at + INTERVAL 24 HOUR AS tutorial
    FROM players p JOIN links l USING (game_id,player_id)
    JOIN cohort c USING (game_id,cohort_id)
    WHERE p.installed_at <= $now
), money AS (
    SELECT i.player_id, sum(revenue_micros) AS revenue,
           count(*)-count(revenue_micros) AS missing,
           count(*)-count(DISTINCT impression_id) AS duplicates
    FROM impressions i JOIN (SELECT DISTINCT game_id,player_id,ts FROM installs) p USING (game_id,player_id)
    WHERE received_at <= $now AND occurred_at >= ts AND occurred_at < ts + INTERVAL 192 HOUR
    GROUP BY i.player_id
), visits AS (
    SELECT DISTINCT player_id FROM level_events
    JOIN (SELECT DISTINCT game_id,player_id,ts FROM installs) p USING (game_id,player_id)
    WHERE received_at <= $now AND occurred_at >= ts + INTERVAL 168 HOUR AND occurred_at < ts + INTERVAL 192 HOUR
), outcomes AS (
    SELECT cohort_id, count(*) AS linked, count(*) FILTER (invalid OR copies > 1) AS bad,
           count(*) FILTER (tutorial) AS tutorials, count(v.player_id) AS returns,
           coalesce(sum(revenue),0) AS revenue, coalesce(sum(missing),0) AS missing,
           coalesce(sum(duplicates),0) AS duplicates
    FROM installs LEFT JOIN money USING (player_id) LEFT JOIN visits v USING (player_id)
    GROUP BY cohort_id
)
SELECT c.cohort_id, acquired, network, creative_id, geo, market_id, paid_impressions, clicks,
       installs, spend_micros, coalesce(linked,0) AS linked, coalesce(bad,0) AS bad,
       coalesce(tutorials,0) AS tutorials, coalesce(returns,0) AS returns,
       coalesce(revenue,0) AS revenue_micros, coalesce(missing,0) AS missing, coalesce(duplicates,0) AS duplicates
FROM cohort c LEFT JOIN outcomes USING (cohort_id) ORDER BY c.cohort_id
