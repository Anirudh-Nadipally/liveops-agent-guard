-- Keyed draws keep streams separate and independent of row order. DuckDB version pinned.
CREATE TEMP MACRO draw(id, stream) AS
    ((hash(getvariable('simulation_seed'), id, stream) % 1000000000) / 1000000000.0);

INSERT INTO players
SELECT game_id, id, starts_at + floor(draw(id,1)*86400)::INT * INTERVAL 1 SECOND,
       IF(draw(id,2)<0.6,'a','b'), IF(draw(id,3)<0.4,'US','IN'),
       IF(draw(id,4)<0.3,'ios','android'), draw(id,5)<0.02
FROM experiments, range(1, getvariable('installs')+1) ids(id);

INSERT INTO assignments
SELECT game_id, experiment_id, player_id,
       IF(draw(player_id,6)<getvariable('treatment_probability'),'T','C'), installed_at
FROM players JOIN experiments USING (game_id)
WHERE NOT is_qa;

-- Initial intent and pace are latent player traits. Only realized levels become events.
CREATE TEMP TABLE play AS
SELECT *, floor(33 * pow(draw(player_id,7), 2.3))::INT AS latent_depth,
       latent_depth AS depth, 5+floor(draw(player_id,15)*6)::INT AS pace,
       IF(arm='T',5,20) AS gate,
       least(1, greatest(0,getvariable('connectivity') + (draw(player_id,8)-0.5)*0.36)) AS connection
FROM assignments;

-- Each session has one connectivity state. Offline queues flush within 36h.
CREATE TEMP MACRO session_online(pid, d, probability) AS draw(pid,100+d) < probability;
-- The only additional ad slots are 5, 10 and 15. Advance the play budget
-- in that order. Exit retains the current level. A restorative break may add
-- one session's capacity, capped at seven days. No later event feeds back.
CREATE TEMP MACRO after_ad(pid, slot, budget, speed, probability) AS
    CASE
        WHEN budget < slot OR NOT session_online(pid, (slot-1)//speed, probability) THEN budget
        WHEN draw(pid,200+slot) < getvariable('early_exit') THEN slot
        WHEN draw(pid,200+slot) < getvariable('early_exit') + getvariable('early_extension')
            THEN least(budget+speed, 7*speed)
        ELSE budget
    END;
UPDATE play SET depth = after_ad(player_id, 5, depth, pace, connection) WHERE gate=5;
UPDATE play SET depth = after_ad(player_id,10, depth, pace, connection) WHERE gate=5;
UPDATE play SET depth = after_ad(player_id,15, depth, pace, connection) WHERE gate=5;
DROP MACRO after_ad;

CREATE TEMP TABLE sessions AS
SELECT player_id, level, (level-1)//pace AS day_idx
FROM play, LATERAL range(1, depth+1) l(level);

-- D7 uses realized progress and the optional direct return shift for exposed T players.
INSERT INTO sessions
WITH exposed AS (
    SELECT DISTINCT player_id FROM play JOIN sessions USING (player_id)
    WHERE arm='T' AND level>=gate AND (level-gate)%5=0
      AND session_online(player_id,day_idx,connection)
)
SELECT p.player_id, depth+extra, 7
FROM play p LEFT JOIN exposed e USING (player_id),
     LATERAL range(1, 2+floor(draw(p.player_id,10)*5)::INT) d(extra)
WHERE draw(p.player_id,9) < least(1, greatest(0, 0.018 + depth*0.006
      + IF(e.player_id IS NULL,0,getvariable('return_shift'))));

INSERT INTO level_events
WITH attempts AS (
    SELECT game_id, player_id*100+level AS eid, player_id, level,
           assigned_at + day_idx * INTERVAL 24 HOUR + level * INTERVAL 3 MINUTE AS ts,
           session_online(player_id,day_idx,connection) AS online
    FROM play JOIN sessions USING (player_id)
)
SELECT game_id, eid, player_id, ts,
       ts + floor(draw(eid,11)*IF(online,600,129600))::INT * INTERVAL 1 SECOND,
       level, online, true, floor(draw(eid,12)*3)::INT, NULL
FROM attempts;

-- One paid interstitial at the gate and each fifth level thereafter when online.
INSERT INTO impressions
SELECT game_id, event_id, player_id, occurred_at,
       occurred_at + floor(draw(event_id,13)*3600)::INT * INTERVAL 1 SECOND,
       'interstitial', floor((0.5+draw(event_id,14))*IF(geo='US',16000,4500))::BIGINT
FROM level_events JOIN play USING (game_id,player_id) JOIN players USING (game_id,player_id)
WHERE online AND level>=gate AND (level-gate)%5=0;

DROP TABLE sessions;
DROP TABLE play;
DROP MACRO session_online;
DROP MACRO draw;
