SET TimeZone = 'UTC';

CREATE TABLE experiments (
    game_id VARCHAR, experiment_id VARCHAR, starts_at TIMESTAMPTZ NOT NULL,
    enrollment_close TIMESTAMPTZ NOT NULL, treatment_share DECIMAL(3,2) CHECK (treatment_share = 0.5) NOT NULL,
    readout TIMESTAMPTZ NOT NULL, watermark TIMESTAMPTZ,
    primary_metric VARCHAR NOT NULL CHECK (primary_metric = 'revenue_d0_d7'),
    guardrail VARCHAR NOT NULL CHECK (guardrail = 'retention_d7'),
    PRIMARY KEY (game_id, experiment_id), CHECK (starts_at < enrollment_close AND enrollment_close <= readout)
);
CREATE TABLE players (
    game_id VARCHAR, player_id BIGINT, installed_at TIMESTAMPTZ NOT NULL,
    creative_id VARCHAR, geo VARCHAR, os VARCHAR, is_qa BOOLEAN NOT NULL,
    PRIMARY KEY (game_id, player_id)
);
-- Preserve raw duplicates for explicit validity checks at review time.
CREATE TABLE assignments (
    game_id VARCHAR NOT NULL, experiment_id VARCHAR NOT NULL, player_id BIGINT NOT NULL,
    arm VARCHAR NOT NULL CHECK (arm IN ('C','T')), assigned_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE level_events (
    game_id VARCHAR NOT NULL, event_id BIGINT NOT NULL, player_id BIGINT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL,
    level INTEGER, online BOOLEAN, completed BOOLEAN, hearts_lost INTEGER, tap_distance_px DOUBLE,
    CHECK (received_at >= occurred_at)
);
CREATE TABLE impressions (
    game_id VARCHAR NOT NULL, impression_id BIGINT NOT NULL, player_id BIGINT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL,
    format VARCHAR, revenue_micros BIGINT NOT NULL, CHECK (received_at >= occurred_at)
);
