-- Idempotent schema, applied by the API on startup.

-- Every accepted reading. (device_id, seq) is the identity of a message:
-- the primary key is what makes duplicate delivery a no-op.
CREATE TABLE IF NOT EXISTS telemetry (
    device_id      text             NOT NULL,
    seq            bigint           NOT NULL,
    ts             timestamptz      NOT NULL,  -- effective event time (see clock handling in README)
    device_ts      timestamptz      NOT NULL,  -- ts exactly as the device sent it, even if absurd
    received_at    timestamptz      NOT NULL,  -- server clock when the message arrived
    clock_suspect  boolean          NOT NULL DEFAULT false,
    soc            double precision NOT NULL,
    temp_c         double precision NOT NULL,
    lat            double precision NOT NULL,
    lon            double precision NOT NULL,
    PRIMARY KEY (device_id, seq)
);
CREATE INDEX IF NOT EXISTS telemetry_device_ts_idx ON telemetry (device_id, ts);

-- One row per bus: its latest state, the alert-rule state, and per-bus counters.
-- The row is locked (SELECT ... FOR UPDATE) while a message for that bus is
-- processed, so readings of one bus are evaluated one at a time.
CREATE TABLE IF NOT EXISTS devices (
    device_id            text PRIMARY KEY,
    first_seen           timestamptz NOT NULL,
    last_seen            timestamptz NOT NULL,  -- server time of the last valid message (drives online/offline)
    latest_seq           bigint,
    latest_ts            timestamptz,           -- effective ts of the newest reading
    soc                  double precision,
    temp_c               double precision,
    lat                  double precision,
    lon                  double precision,
    hot_streak           integer NOT NULL DEFAULT 0,  -- consecutive readings above 55
    streak_max_temp      double precision,
    msg_count            bigint  NOT NULL DEFAULT 0,
    duplicate_count      bigint  NOT NULL DEFAULT 0,
    out_of_order_count   bigint  NOT NULL DEFAULT 0,
    clock_suspect_count  bigint  NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id    bigserial PRIMARY KEY,
    device_id   text             NOT NULL,
    status      text             NOT NULL CHECK (status IN ('open', 'closed')),
    opened_at   timestamptz      NOT NULL,
    closed_at   timestamptz,
    max_temp_c  double precision NOT NULL,
    open_seq    bigint,
    close_seq   bigint
);
-- The database itself guarantees "at most one open alert per bus".
CREATE UNIQUE INDEX IF NOT EXISTS alerts_one_open_per_device
    ON alerts (device_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS alerts_status_opened_idx ON alerts (status, opened_at DESC);

-- Messages we refused, with the reason. Kept so they are counted and debuggable.
CREATE TABLE IF NOT EXISTS rejected_messages (
    id           bigserial PRIMARY KEY,
    received_at  timestamptz NOT NULL DEFAULT now(),
    reason       text        NOT NULL,
    detail       text,
    device_id    text,        -- best effort: present only if it could be read
    raw_body     text         -- truncated
);
CREATE INDEX IF NOT EXISTS rejected_device_idx ON rejected_messages (device_id, received_at DESC);
CREATE INDEX IF NOT EXISTS rejected_received_idx ON rejected_messages (received_at DESC);

-- Added for the dashboard's health check.
ALTER TABLE devices ADD COLUMN IF NOT EXISTS last_duplicate_at timestamptz;
