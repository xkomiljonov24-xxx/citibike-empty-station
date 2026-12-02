-- Citi Bike empty-station project: database schema.
-- All collection tables are append-only: rows are never updated or deleted, so what was
-- available at an earlier decision time can always be reconstructed (see docs/decisions.md).

CREATE TABLE IF NOT EXISTS polls (
    poll_id              BIGSERIAL PRIMARY KEY,
    collector_id         TEXT        NOT NULL CHECK (collector_id IN ('A', 'B')),
    feed                 TEXT        NOT NULL CHECK (feed IN ('station_status', 'station_information', 'weather')),
    scheduled_slot       TIMESTAMPTZ NOT NULL,
    request_sent_at      TIMESTAMPTZ NOT NULL,
    response_received_at TIMESTAMPTZ,
    http_status          INTEGER,
    source_url           TEXT        NOT NULL,
    feed_last_updated    TIMESTAMPTZ,
    feed_ttl_seconds     INTEGER,
    response_sha256      TEXT,
    n_records            INTEGER     CHECK (n_records >= 0),
    n_rejected           INTEGER     CHECK (n_rejected >= 0),
    error                TEXT,
    collector_version    TEXT        NOT NULL,
    available_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (collector_id, feed, scheduled_slot),
    CHECK (response_received_at IS NULL OR response_received_at >= request_sent_at),
    CHECK (available_at >= request_sent_at)
);

-- Static station attributes, stored as a daily snapshot from station_information.
CREATE TABLE IF NOT EXISTS station_info_snapshots (
    poll_id      BIGINT  NOT NULL REFERENCES polls (poll_id),
    station_id   TEXT    NOT NULL,
    name         TEXT    NOT NULL,
    lat          DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon          DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180),
    capacity     INTEGER CHECK (capacity >= 0),
    region_id    TEXT,
    PRIMARY KEY (poll_id, station_id)
);

-- One row per distinct station report. The same report can be returned by many polls.
CREATE TABLE IF NOT EXISTS source_reports (
    report_id            BIGSERIAL PRIMARY KEY,
    station_id           TEXT        NOT NULL,
    last_reported        TIMESTAMPTZ NOT NULL,
    num_bikes_available  INTEGER     NOT NULL CHECK (num_bikes_available >= 0),
    num_ebikes_available INTEGER     CHECK (num_ebikes_available >= 0),
    num_docks_available  INTEGER     NOT NULL CHECK (num_docks_available >= 0),
    is_installed         BOOLEAN     NOT NULL,
    is_renting           BOOLEAN     NOT NULL,
    is_returning         BOOLEAN     NOT NULL,
    first_poll_id        BIGINT      NOT NULL REFERENCES polls (poll_id),
    available_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (station_id, last_reported)
);

-- Analytical unit: one station at one scheduled 10-minute slot, as seen by one collector.
CREATE TABLE IF NOT EXISTS station_observations (
    obs_id             BIGSERIAL PRIMARY KEY,
    poll_id            BIGINT      NOT NULL REFERENCES polls (poll_id),
    collector_id       TEXT        NOT NULL CHECK (collector_id IN ('A', 'B')),
    scheduled_slot     TIMESTAMPTZ NOT NULL,
    station_id         TEXT        NOT NULL,
    report_id          BIGINT      NOT NULL REFERENCES source_reports (report_id),
    report_age_seconds INTEGER     NOT NULL,
    is_fresh           BOOLEAN     NOT NULL,
    available_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (scheduled_slot, station_id, collector_id)
);

-- Open-Meteo "current" values are model-derived estimates, not sensor readings.
CREATE TABLE IF NOT EXISTS weather_observations (
    poll_id          BIGINT      PRIMARY KEY REFERENCES polls (poll_id),
    valid_time       TIMESTAMPTZ NOT NULL,
    interval_seconds INTEGER,
    temperature      DOUBLE PRECISION,
    precipitation    DOUBLE PRECISION CHECK (precipitation >= 0),
    wind_speed       DOUBLE PRECISION CHECK (wind_speed >= 0),
    units            JSONB       NOT NULL,
    model_source     TEXT        NOT NULL,
    available_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Records that failed validation are kept with the reason, never silently dropped.
CREATE TABLE IF NOT EXISTS rejected_records (
    rejected_id  BIGSERIAL PRIMARY KEY,
    poll_id      BIGINT NOT NULL REFERENCES polls (poll_id),
    station_id   TEXT,
    reason       TEXT   NOT NULL,
    raw_record   JSONB  NOT NULL
);

-- Fixed Manhattan cohort, chosen once from the first collection day (scripts/select_cohort.py).
CREATE TABLE IF NOT EXISTS cohort_stations (
    station_id        TEXT PRIMARY KEY,
    selected_poll_id  BIGINT NOT NULL REFERENCES polls (poll_id),
    boundary_file     TEXT   NOT NULL,
    boundary_sha256   TEXT   NOT NULL,
    selected_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Audit log of blocked change attempts on append-only tables.
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id    BIGSERIAL PRIMARY KEY,
    table_name  TEXT        NOT NULL,
    operation   TEXT        NOT NULL,
    happened_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    db_user     TEXT        NOT NULL DEFAULT current_user
);

CREATE OR REPLACE FUNCTION block_change() RETURNS trigger AS $$
BEGIN
    INSERT INTO audit_log (table_name, operation) VALUES (TG_TABLE_NAME, TG_OP);
    RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['polls', 'source_reports', 'station_observations',
                             'weather_observations', 'station_info_snapshots', 'cohort_stations']
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I_append_only ON %I', t, t);
        EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON %I
                        FOR EACH ROW EXECUTE FUNCTION block_change()', t, t);
    END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS idx_obs_station_slot ON station_observations (station_id, scheduled_slot);
CREATE INDEX IF NOT EXISTS idx_obs_available ON station_observations (available_at);
CREATE INDEX IF NOT EXISTS idx_reports_station ON source_reports (station_id, last_reported);
CREATE INDEX IF NOT EXISTS idx_polls_slot ON polls (scheduled_slot);

-- Canonical observation per (slot, station): collector A preferred, B only when A is missing.
-- Queries that reconstruct an earlier decision time must filter on available_at first
-- (see collector/queries.py: observations_available_at).
CREATE OR REPLACE VIEW canonical_observations AS
SELECT DISTINCT ON (o.scheduled_slot, o.station_id)
       o.scheduled_slot, o.station_id, o.collector_id, o.poll_id, o.is_fresh,
       o.report_age_seconds, o.available_at,
       r.last_reported, r.num_bikes_available, r.num_ebikes_available,
       r.num_docks_available, r.is_installed, r.is_renting, r.is_returning
FROM station_observations o
JOIN source_reports r ON r.report_id = o.report_id
ORDER BY o.scheduled_slot, o.station_id, o.collector_id;

-- Live dashboard predictions (operational demonstration only, NOT the assessed test replay).
CREATE TABLE IF NOT EXISTS live_predictions (
    prediction_id       BIGSERIAL PRIMARY KEY,
    decision_time       TIMESTAMPTZ NOT NULL,
    origin_slot         TIMESTAMPTZ NOT NULL,
    station_id          TEXT        NOT NULL,
    probability         DOUBLE PRECISION NOT NULL CHECK (probability BETWEEN 0 AND 1),
    rank                INTEGER     NOT NULL CHECK (rank >= 1),
    model_name          TEXT        NOT NULL,
    model_version       TEXT        NOT NULL,
    inputs_available_by TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (origin_slot, station_id, model_version)
);
DROP TRIGGER IF EXISTS live_predictions_append_only ON live_predictions;
CREATE TRIGGER live_predictions_append_only BEFORE UPDATE OR DELETE ON live_predictions
    FOR EACH ROW EXECUTE FUNCTION block_change();
