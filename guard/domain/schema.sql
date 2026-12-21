-- Applied only to M2 snapshots. Unknown amounts must remain observable.
ALTER TABLE impressions ALTER COLUMN revenue_micros DROP NOT NULL;
CREATE TABLE studies (
    game_id VARCHAR, study_id VARCHAR, design VARCHAR NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL, enrollment_close TIMESTAMPTZ NOT NULL,
    readout TIMESTAMPTZ NOT NULL, watermark TIMESTAMPTZ,
    markets INTEGER, base_micros BIGINT, test_micros BIGINT,
    PRIMARY KEY(game_id, study_id), CHECK(starts_at < enrollment_close AND enrollment_close <= readout)
);
CREATE TABLE spend (
    game_id VARCHAR, study_id VARCHAR, cohort_id BIGINT, acquired DATE NOT NULL,
    network VARCHAR NOT NULL, creative_id VARCHAR NOT NULL, geo VARCHAR NOT NULL,
    market_id INTEGER NOT NULL, paid_impressions INTEGER NOT NULL, clicks INTEGER NOT NULL,
    installs INTEGER NOT NULL, spend_micros BIGINT, received_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(game_id, cohort_id),
    UNIQUE(game_id, study_id, acquired, network, creative_id, geo, market_id)
);
CREATE TABLE billing (
    game_id VARCHAR, study_id VARCHAR, creative_id VARCHAR, network VARCHAR,
    billed_micros BIGINT, received_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(game_id, study_id, creative_id, network)
);
-- Raw links can collide. Check uniqueness at the decision timestamp.
CREATE TABLE attribution (
    game_id VARCHAR NOT NULL, player_id BIGINT NOT NULL, cohort_id BIGINT,
    received_at TIMESTAMPTZ NOT NULL, tutorial_at TIMESTAMPTZ, tutorial_received_at TIMESTAMPTZ
);
CREATE TABLE market_arms (
    game_id VARCHAR, study_id VARCHAR, creative_id VARCHAR, market_id INTEGER,
    arm VARCHAR CHECK (arm IN ('C','T')) NOT NULL, assigned_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(game_id, study_id, market_id)
);
CREATE TABLE sessions (
    game_id VARCHAR, session_id BIGINT, player_id BIGINT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL,
    minutes INTEGER NOT NULL CHECK(minutes>0), online BOOLEAN, slots INTEGER NOT NULL CHECK(slots>=0),
    PRIMARY KEY(game_id,session_id), CHECK(received_at >= occurred_at)
);
-- A rendered impression carries the slot ID as its impression ID.
CREATE TABLE ad_slots (
    game_id VARCHAR, slot_id BIGINT, session_id BIGINT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL,
    eligible BOOLEAN, requested BOOLEAN, filled BOOLEAN, rendered BOOLEAN,
    PRIMARY KEY(game_id,slot_id), CHECK(received_at >= occurred_at)
);
CREATE TABLE taps (
    game_id VARCHAR, tap_id BIGINT, player_id BIGINT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL,
    density INTEGER NOT NULL, width_px INTEGER, distance_px INTEGER,
    success BOOLEAN NOT NULL, heart_lost INTEGER NOT NULL, offer BOOLEAN NOT NULL, viewed BOOLEAN NOT NULL,
    PRIMARY KEY(game_id,tap_id), CHECK(received_at>=occurred_at), CHECK(NOT viewed OR offer),
    CHECK(width_px>0 AND distance_px>=0)
);
