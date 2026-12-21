-- One row per assigned player before joining sessions, one render per slot.
WITH roster AS (
    SELECT game_id, player_id, assigned_at FROM assignments
    WHERE game_id=$game AND experiment_id=$key AND assigned_at <= $now
), activity AS (
    SELECT * FROM sessions JOIN roster USING (game_id,player_id)
    WHERE received_at <= $now AND occurred_at >= assigned_at AND occurred_at < assigned_at + INTERVAL 192 HOUR
), money AS (
    SELECT player_id, impression_id AS slot_id, sum(revenue_micros) AS micros,
           count(*)-count(revenue_micros) AS missing, count(*) AS copies
    FROM impressions JOIN roster USING (game_id,player_id)
    WHERE received_at <= $now AND occurred_at >= assigned_at AND occurred_at < assigned_at + INTERVAL 192 HOUR
    GROUP BY player_id, impression_id
), funnel AS (
    SELECT s.session_id, count(*) AS seen,
           count(*) FILTER (s.online AND a.eligible) AS eligible,
           count(*) FILTER (s.online AND a.eligible AND requested) AS requests,
           count(*) FILTER (s.online AND a.eligible AND filled) AS fills,
           count(m.slot_id) AS renders,
           count(*) FILTER(rendered AND m.slot_id IS NULL) AS missing_renders,
           count(*) FILTER (a.eligible IS NULL OR requested IS NULL OR filled IS NULL OR rendered IS NULL) AS missing,
           count(*) FILTER ((requested AND (NOT s.online OR NOT a.eligible))
              OR (filled AND NOT requested) OR (rendered AND NOT filled) OR (m.slot_id IS NOT NULL AND NOT rendered)
              OR a.occurred_at < s.occurred_at OR m.copies>1) AS invalid
    FROM activity s JOIN ad_slots a USING(game_id,session_id)
    LEFT JOIN money m ON m.slot_id=a.slot_id AND m.player_id=s.player_id
    WHERE a.received_at <= $now AND a.occurred_at < assigned_at + INTERVAL 192 HOUR
    GROUP BY s.session_id
)
SELECT (SELECT count(*) FROM roster) AS assigned,
       count(*) AS sessions, count(*) FILTER(online) AS online_sessions,
       count(*) FILTER(NOT online) AS offline_sessions, count(*) FILTER(online IS NULL) AS unknown_sessions,
       sum(minutes) AS minutes, sum(minutes) FILTER(online) AS online_minutes,
       sum(minutes) FILTER(NOT online) AS offline_minutes, sum(minutes) FILTER(online IS NULL) AS unknown_minutes,
       sum(slots) AS expected_slots, sum(seen) AS received_slots,
       count(*) FILTER (slots != coalesce(seen,0)) AS incomplete_sessions,
       sum(eligible) AS eligible, sum(requests) AS requests, sum(fills) AS fills, sum(renders) AS renders,
       sum(missing_renders) AS missing_renders, sum(invalid) AS invalid, sum(missing) AS unknown_stages,
       (SELECT count(*) FROM money) AS paid_rows, (SELECT sum(missing) FROM money) AS missing_money,
       (SELECT sum(micros) FROM money) AS revenue_micros
FROM activity LEFT JOIN funnel USING(session_id)
