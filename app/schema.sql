CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Every numeric reading from every sensor (generic: new sensors = new metric names)
CREATE TABLE IF NOT EXISTS sensor_data (
    time        TIMESTAMPTZ      NOT NULL,
    gateway_id  TEXT             NOT NULL,
    source      TEXT             NOT NULL,   -- 'gateway' or a sensor node id
    metric      TEXT             NOT NULL,
    value       DOUBLE PRECISION NOT NULL
);
SELECT create_hypertable('sensor_data', 'time', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS sensor_data_gw_metric_time ON sensor_data (gateway_id, metric, time DESC);

CREATE TABLE IF NOT EXISTS gateways (
    gateway_id         TEXT PRIMARY KEY,
    name               TEXT,
    mode               TEXT NOT NULL DEFAULT 'auto',      -- auto | manual
    cover_state        TEXT NOT NULL DEFAULT 'unknown',   -- open | closed | moving | unknown
    closed_by_system   BOOLEAN NOT NULL DEFAULT FALSE,
    online             BOOLEAN NOT NULL DEFAULT FALSE,
    ip                 TEXT,
    last_seen          TIMESTAMPTZ,
    laundry_started_at TIMESTAMPTZ,
    dry_score          DOUBLE PRECISION NOT NULL DEFAULT 0,
    dry_notified       BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS images (
    id             BIGSERIAL PRIMARY KEY,
    time           TIMESTAMPTZ NOT NULL DEFAULT now(),
    gateway_id     TEXT NOT NULL,
    path           TEXT NOT NULL,
    annotated_path TEXT
);
CREATE INDEX IF NOT EXISTS images_gw_time ON images (gateway_id, time DESC);

-- Computer-vision + AI-service results
CREATE TABLE IF NOT EXISTS inference (
    time             TIMESTAMPTZ NOT NULL,
    gateway_id       TEXT NOT NULL,
    image_id         BIGINT,
    weather_label    TEXT,
    rain_probability DOUBLE PRECISION,
    cloud_cover_pct  DOUBLE PRECISION,
    dark_cloud_pct   DOUBLE PRECISION,
    sky_brightness   DOUBLE PRECISION,
    darkening_rate   DOUBLE PRECISION,
    laundry_count    INTEGER,
    latency_ms       JSONB,
    ai               JSONB
);
SELECT create_hypertable('inference', 'time', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS inference_gw_time ON inference (gateway_id, time DESC);

-- Every Decision Engine evaluation (risk + what it decided and why)
CREATE TABLE IF NOT EXISTS decision_log (
    time        TIMESTAMPTZ NOT NULL,
    gateway_id  TEXT NOT NULL,
    risk_score  DOUBLE PRECISION NOT NULL,
    rule_risk   DOUBLE PRECISION NOT NULL,
    ai_risk     DOUBLE PRECISION,
    components  JSONB NOT NULL,
    action      TEXT NOT NULL,      -- none | warn | close | open | notify
    source      TEXT NOT NULL,      -- rule | ai | rain | manual | offline
    reason      TEXT
);
SELECT create_hypertable('decision_log', 'time', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS decision_gw_time ON decision_log (gateway_id, time DESC);

CREATE TABLE IF NOT EXISTS gateway_events (
    time        TIMESTAMPTZ NOT NULL,
    gateway_id  TEXT NOT NULL,
    event_type  TEXT NOT NULL,
    detail      JSONB
);
SELECT create_hypertable('gateway_events', 'time', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS events_gw_time ON gateway_events (gateway_id, time DESC);
