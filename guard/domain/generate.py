"""Synthetic assumptions only. Each call populates a fresh M2 snapshot."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from random import Random

GAME = "rings"
START = datetime(2026, 2, 1, tzinfo=timezone.utc)
READOUT = START + timedelta(days=13)
RECENT = START + timedelta(days=5)


def register(db, seed, key, design, now, days=1, markets=None, base=None, test=None):
    db.execute("INSERT INTO studies VALUES (?,?,?,?,?,?,?,?,?,?)",
               [GAME, key, design, START, START + timedelta(days=days), READOUT, now - timedelta(days=1), markets, base, test])
    db.execute("SET VARIABLE synthetic_seed=?", [seed])
    db.execute("""CREATE TEMP MACRO draw(id,stream) AS
        ((hash(getvariable('synthetic_seed'),id,stream)%1000000000)/1000000000.0)""")


def finish(db):
    db.execute("DROP MACRO draw; RESET VARIABLE synthetic_seed")


@dataclass(frozen=True)
class Creative:
    name: str
    click: float = .08
    convert: float = .25
    tutorial: float = .82
    us_share: float = .5


def campaigns(db, seed, key, creatives, now=READOUT, markets=None, base=10_000_000,
              test=15_000_000, marginal_yield=.96):
    rng = Random(seed)
    register(db, seed, key, "market_randomized" if markets else "history", now,
             1 if markets else 2, markets, base if markets else None, test if markets else None)
    treated = set(rng.sample(range(markets), markets // 2)) if markets else set()
    db.execute("CREATE TEMP TABLE intent(creative_id VARCHAR, chance DOUBLE)")
    cohort = 0
    for creative in creatives:
        db.execute("INSERT INTO intent VALUES (?,?)", [creative.name, creative.tutorial])
        invoices = {}
        for m in range(markets or 24):
            day = START if markets else START + timedelta(days=m % 2)
            network = "alpha" if m % 4 < 2 else "beta"
            cost = test if m in treated else base
            invoices[network] = invoices.get(network, 0) + cost
            if markets:
                db.execute("INSERT INTO market_arms VALUES (?,?,?,?,?,?)",
                           [GAME, key, creative.name, m, "T" if m in treated else "C", START])
            # A larger buy reaches some less responsive inventory in the same market.
            conversion = creative.convert * ((base + marginal_yield * (cost - base)) / cost)
            us = round(cost * creative.us_share)
            for geo, amount in (("US", us), ("IN", cost - us)):
                cohort += 1
                paid = amount // 4000
                clicks = sum(rng.random() < creative.click for _ in range(paid))
                installs = sum(rng.random() < conversion for _ in range(clicks))
                db.execute("INSERT INTO spend VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           [GAME, key, cohort, day.date(), network, creative.name, geo, m, paid, clicks,
                            installs, amount, day + timedelta(days=1)])
        for network, amount in invoices.items():
            db.execute("INSERT INTO billing VALUES (?,?,?,?,?,?)",
                       [GAME, key, creative.name, network, amount, START + timedelta(days=3)])
    db.execute("""
        CREATE TEMP TABLE recruits AS
        WITH ids AS (
            SELECT *, cohort_id*100000+i AS pid FROM spend JOIN intent USING(creative_id),
                 LATERAL range(installs) t(i)
        )
        SELECT *, acquired::TIMESTAMPTZ + floor(draw(pid,1)*86400)::INT * INTERVAL 1 SECOND AS ts,
               draw(pid,2)<chance AS trained
        FROM ids;
        INSERT INTO players SELECT game_id,pid,ts,creative_id,geo,'android',false FROM recruits;
        INSERT INTO attribution
        SELECT game_id,pid,cohort_id,ts+INTERVAL 1 MINUTE,
               IF(trained,ts+INTERVAL 15 MINUTE,NULL),IF(trained,ts+INTERVAL 1 HOUR,NULL)
        FROM recruits;
        INSERT INTO level_events
        SELECT game_id,pid,pid,ts+INTERVAL 170 HOUR,ts+INTERVAL 172 HOUR,12,true,true,0,NULL
        FROM recruits WHERE draw(pid,3)<IF(trained,.25,.01);
        INSERT INTO impressions
        SELECT game_id,pid*100+j,pid,ts+j*INTERVAL 7 HOUR,ts+j*INTERVAL 7 HOUR+INTERVAL 10 MINUTE,
               'interstitial',floor((.75+.5*draw(pid*100+j,5))*IF(geo='US',35000,15000))::BIGINT
        FROM recruits, LATERAL range(1,IF(trained,13+floor(draw(pid,4)*9)::INT,1)) v(j);
        DROP TABLE recruits;
        DROP TABLE intent;
    """)
    finish(db)


def roster(db, seed, key, design, n):
    register(db, seed, key, design, READOUT)
    db.execute("""
        INSERT INTO players SELECT game_id,i,starts_at+floor(draw(i,1)*3600)::INT*INTERVAL 1 SECOND,
            'organic','IN',IF(draw(i,12)<.4,'ios','android'),false
        FROM studies, range(1,?) t(i)
    """, [n + 1])
    db.execute("""
        INSERT INTO assignments SELECT game_id,study_id,player_id,
        IF(design='delivery' OR draw(player_id,3)<.5,'C','T'),installed_at
        FROM players JOIN studies USING(game_id)
    """)


def pipeline(db, seed, key, *, n=500, online=.85, request=.96, fill=.91, render=.95, missing=0):
    roster(db, seed, key, "delivery", n)
    db.execute("""
        INSERT INTO sessions
        WITH play AS (
            SELECT game_id,player_id*10+d AS sid,player_id,assigned_at+d*INTERVAL 24 HOUR AS ts
            FROM assignments,range(6) t(d)
        )
        SELECT game_id,sid,player_id,ts,ts+INTERVAL 2 HOUR,12+floor(draw(sid,4)*12)::INT,
               draw(sid,5)<? ,2 FROM play
    """, [online])
    db.execute("""
        INSERT INTO ad_slots
        WITH slots AS (
            SELECT game_id,session_id*10+j AS id,session_id,occurred_at+j*INTERVAL 5 MINUTE AS ts,online
            FROM sessions,range(1,3) t(j)
        )
        SELECT game_id,id,session_id,ts,ts+INTERVAL 2 HOUR,draw(id,6)<.95 AS eligible,
               eligible AND online AND draw(id,7)<? AS requested,requested AND draw(id,8)<? AS filled,filled AND draw(id,9)<?
        FROM slots
    """, [request, fill, render])
    db.execute("""
        INSERT INTO impressions SELECT game_id,slot_id,player_id,a.occurred_at,a.received_at,
               'interstitial',5000+floor(draw(slot_id,10)*10000)::INT
        FROM ad_slots a JOIN sessions USING(game_id,session_id) WHERE rendered
    """)
    db.execute("UPDATE sessions SET online=NULL WHERE draw(session_id,11)<?", [missing])
    finish(db)


def boards(db, seed, key, *, randomized=False, n=8000, spatial=1., logic=.14, crowding=.36):
    roster(db, seed, key, "hitbox_randomized" if randomized else "board_observation", n)
    # Latent sources of mistakes are draws. Retain only visible outcomes and geometry.
    db.execute("""
        CREATE TEMP TABLE moves AS
        WITH candidates AS (
            SELECT game_id,player_id,assigned_at,player_id*10+j AS id, j,
                   IF(draw(player_id,2)<.4,390,780) AS width,
                   IF(design='hitbox_randomized' OR arm='T',28,12) AS density,
                   IF(design='hitbox_randomized' AND arm='T',floor(.01*width),0) AS allowance
            FROM assignments JOIN studies USING(game_id),range(1,6) t(j)
            WHERE draw(player_id,15)<.94
        ), geometry AS (
            SELECT *,CASE WHEN draw(id,20)<? THEN ceil((.03+draw(id,21)*.12)*width)
                     WHEN draw(id,22)<IF(density=28,?+IF(width<480,.1,0),.06)
                     THEN ceil(draw(id,23)*.013*width) ELSE 0 END AS miss
            FROM candidates
        ), attempts AS (
            SELECT *, miss<=allowance AS success,
                   NOT success AND draw(id,24)<.65 AS offer, offer AND draw(id,25)<.58 AS viewed,
                   NOT success AND NOT viewed AND draw(id,26)<.12 AS quits
            FROM geometry
        )
        SELECT * FROM attempts
        WINDOW prior_moves AS (PARTITION BY player_id ORDER BY j ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
        QUALIFY coalesce(sum(success::INT) OVER prior_moves,0)<3
            AND coalesce(sum(quits::INT) OVER prior_moves,0)=0
    """, [logic, crowding])
    db.execute("""
        INSERT INTO taps
        SELECT game_id,id,player_id,assigned_at+j*INTERVAL 1 MINUTE,assigned_at+INTERVAL 1 HOUR,
               density,width,IF(draw(id,27)<?,greatest(0,miss-allowance),NULL),
               success,(NOT success)::INT,offer,viewed
        FROM moves
    """, [spatial])
    db.execute("""
        INSERT INTO level_events
        SELECT game_id,player_id*10,player_id,assigned_at+INTERVAL 10 MINUTE,assigned_at+INTERVAL 1 HOUR,
               1,true,sum(success::INT)=3,sum((NOT success)::INT),NULL
        FROM moves GROUP BY game_id,player_id,assigned_at;
        INSERT INTO level_events
        SELECT game_id,event_id+d,player_id,occurred_at+d*INTERVAL 24 HOUR,received_at+d*INTERVAL 24 HOUR,
               2,true,false,0,NULL
        FROM level_events, (VALUES (1),(7)) days(d)
        WHERE draw(player_id,30+d)<IF(d=1, IF(completed,.65,.19), IF(completed,.24,.04));
        INSERT INTO impressions
        SELECT game_id,tap_id,player_id,occurred_at,received_at,'rewarded',6000
        FROM taps WHERE viewed;
        INSERT INTO impressions
        SELECT game_id,event_id,player_id,occurred_at,received_at,'interstitial',12000
        FROM level_events WHERE completed;
        DROP TABLE moves;
    """)
    finish(db)
