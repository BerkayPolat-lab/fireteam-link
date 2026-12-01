-- Fireteam Link command-post database, reference schema for user_version 2.
-- Decision 0015 (plan P2); table ownership from decision 0013 (plan P0).
--
-- File: /var/lib/fireteam-link/fireteam.db
-- Every connection sets these pragmas before any other statement:
--   PRAGMA journal_mode = WAL;
--   PRAGMA synchronous = FULL;
--   PRAGMA foreign_keys = ON;
--   PRAGMA busy_timeout = 5000;
--
-- Conventions:
--   * Every table is STRICT.
--   * Times are INTEGER milliseconds since the Unix epoch (UTC) with an _ms suffix.
--     GNSS sample times stay in seconds as fix_time, as on the wire.
--   * Coordinates are INTEGER lat_e7 and lon_e7, exactly as received.
--   * The comment "-- owner: <service>" above each table names its only writer.
--     The changes table is appended to by every writer and purged by the api.

PRAGMA user_version = 2;

-- ---------------------------------------------------------------------------------------------
-- ingest
-- ---------------------------------------------------------------------------------------------

-- owner: ingest
CREATE TABLE devices (
    dev_id              INTEGER PRIMARY KEY CHECK (dev_id BETWEEN 1 AND 253),
    label               TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 16),  -- callsign
    key_ver             INTEGER NOT NULL CHECK (key_ver BETWEEN 0 AND 65535),
    enabled             INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    updated_at_ms       INTEGER NOT NULL      -- synced from the keystore; never holds keys
) STRICT;

-- owner: ingest
CREATE TABLE device_link_state (
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL CHECK (key_ver BETWEEN 0 AND 65535),
    uplink_highest      INTEGER NOT NULL DEFAULT 0 CHECK (uplink_highest BETWEEN 0 AND 4294967295),
    uplink_bitmap       INTEGER NOT NULL DEFAULT 0,   -- 64-bit window (S3), stored as signed int64
    downlink_next       INTEGER NOT NULL DEFAULT 1 CHECK (downlink_next BETWEEN 1 AND 4294967296),
    downlink_highest    INTEGER NOT NULL DEFAULT 0 CHECK (downlink_highest BETWEEN 0 AND 4294967295),
    downlink_bitmap     INTEGER NOT NULL DEFAULT 0,   -- downlink counters already used (S2, S3)
    updated_at_ms       INTEGER NOT NULL,
    PRIMARY KEY (dev_id, key_ver)
) STRICT;

-- owner: ingest
CREATE TABLE packets (
    packet_id           INTEGER PRIMARY KEY,
    msg_key             TEXT NOT NULL UNIQUE,         -- "{dev}:{key_ver}:{counter}"
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    counter             INTEGER NOT NULL CHECK (counter BETWEEN 1 AND 4294967295),
    type                TEXT NOT NULL CHECK (type IN ('STATUS', 'SOS', 'MAN_DOWN', 'COMMAND_ACK')),
    received_at_ms      INTEGER NOT NULL,
    rssi_dbm_x10        INTEGER NOT NULL,
    snr_db_x4           INTEGER NOT NULL,
    freq_err_hz         INTEGER NOT NULL,
    gw_uptime_ms        INTEGER NOT NULL,
    hop_count           INTEGER NOT NULL CHECK (hop_count BETWEEN 0 AND 3),   -- untrusted (S4)
    last_hop            INTEGER NOT NULL CHECK (last_hop BETWEEN 0 AND 255),  -- untrusted (S4)
    UNIQUE (dev_id, key_ver, counter)
) STRICT;

CREATE INDEX packets_received ON packets (received_at_ms);

-- owner: ingest
CREATE TABLE rejections (
    rejection_id        INTEGER PRIMARY KEY,
    received_at_ms      INTEGER NOT NULL,
    reason              TEXT NOT NULL CHECK (reason IN       -- spec 3.4, receive steps 1 to 6
                          ('truncated', 'trailing_bytes', 'unsupported_version',
                           'unknown_type', 'reserved_bits', 'hop_fields', 'wrong_network',
                           'sender_or_direction', 'duplicate', 'stale', 'auth_failed',
                           'body_invalid')),
    claimed_src         INTEGER CHECK (claimed_src BETWEEN 0 AND 255),  -- NULL if no header
    counter             INTEGER,
    length              INTEGER NOT NULL CHECK (length BETWEEN 0 AND 255),
    rssi_dbm_x10        INTEGER,
    snr_db_x4           INTEGER
) STRICT;

CREATE INDEX rejections_received ON rejections (received_at_ms);

-- owner: ingest
CREATE TABLE gateway_status (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),   -- single row
    connected           INTEGER NOT NULL CHECK (connected IN (0, 1)),
    boot_id             INTEGER,
    firmware            TEXT,
    radio_profile_id    INTEGER,
    hello_at_ms         INTEGER,
    heartbeat_at_ms     INTEGER,
    rx_ok               INTEGER NOT NULL DEFAULT 0,
    rx_crc_errors       INTEGER NOT NULL DEFAULT 0,
    tx_ok               INTEGER NOT NULL DEFAULT 0,
    tx_failed           INTEGER NOT NULL DEFAULT 0,
    serial_errors       INTEGER NOT NULL DEFAULT 0,
    queue_depth         INTEGER NOT NULL DEFAULT 0,
    updated_at_ms       INTEGER NOT NULL
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- state
-- ---------------------------------------------------------------------------------------------

-- owner: state
CREATE TABLE trackers (
    dev_id              INTEGER PRIMARY KEY REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    last_seen_at_ms     INTEGER,            -- refreshed only by authenticated traffic (S3)
    last_counter        INTEGER,            -- newest uplink counter applied to the fields below
    battery_mv          INTEGER,
    flags               INTEGER NOT NULL DEFAULT 0,
    moving              INTEGER NOT NULL DEFAULT 0 CHECK (moving IN (0, 1)),
    fix_time            INTEGER,            -- marker position, ordered by fix_time (S6)
    lat_e7              INTEGER,
    lon_e7              INTEGER,
    speed_cms           INTEGER,
    hdop_x10            INTEGER,
    sats                INTEGER,
    comms_lost          INTEGER NOT NULL DEFAULT 0 CHECK (comms_lost IN (0, 1))
) STRICT;

-- owner: state
CREATE TABLE trail_points (
    dev_id              INTEGER NOT NULL,
    fix_time            INTEGER NOT NULL,   -- GNSS UTC seconds from the tracker
    lat_e7              INTEGER NOT NULL,
    lon_e7              INTEGER NOT NULL,
    received_at_ms      INTEGER NOT NULL,   -- Pi clock, for latency analysis only
    PRIMARY KEY (dev_id, fix_time)
) STRICT;

-- owner: state
CREATE TABLE urgent_events (
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    event_id            INTEGER NOT NULL CHECK (event_id BETWEEN 1 AND 65535),
    event_type          TEXT NOT NULL CHECK (event_type IN ('SOS', 'MAN_DOWN')),
    first_received_at_ms INTEGER NOT NULL,
    last_received_at_ms INTEGER NOT NULL,
    first_counter       INTEGER NOT NULL,
    last_counter        INTEGER NOT NULL,   -- newest copy; a clearing STATUS must be newer (P2)
    copies              INTEGER NOT NULL DEFAULT 1 CHECK (copies >= 1),
    fix_time            INTEGER NOT NULL,
    lat_e7              INTEGER NOT NULL,
    lon_e7              INTEGER NOT NULL,
    PRIMARY KEY (dev_id, key_ver, event_id)   -- one row per logical event (S5)
) STRICT;

-- owner: state
CREATE TABLE alerts (
    alert_id            INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN
                          ('sos', 'man_down', 'comms_loss', 'geofence_enter', 'geofence_exit')),
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    raised_at_ms        INTEGER NOT NULL,
    cleared_at_ms       INTEGER,            -- NULL while active; equal to raised_at_ms for geofence alerts
    key_ver             INTEGER,            -- with event_id, the urgent event behind an sos or man_down alert
    event_id            INTEGER,
    geofence_id         INTEGER REFERENCES geofences(geofence_id),
    fix_time            INTEGER,
    lat_e7              INTEGER,
    lon_e7              INTEGER
) STRICT;

CREATE INDEX alerts_active ON alerts (cleared_at_ms) WHERE cleared_at_ms IS NULL;
CREATE UNIQUE INDEX alerts_active_event ON alerts (dev_id, key_ver, event_id)
    WHERE cleared_at_ms IS NULL AND event_id IS NOT NULL;

-- owner: state
CREATE TABLE geofence_membership (
    geofence_id         INTEGER NOT NULL REFERENCES geofences(geofence_id),
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    inside              INTEGER NOT NULL CHECK (inside IN (0, 1)),
    geofence_version    INTEGER NOT NULL CHECK (geofence_version >= 1),  -- fence version used
    fix_time            INTEGER NOT NULL,   -- marker sample the membership was computed from
    updated_at_ms       INTEGER NOT NULL,
    PRIMARY KEY (geofence_id, dev_id)
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- outbox
-- ---------------------------------------------------------------------------------------------

-- owner: outbox
CREATE TABLE messages (
    message_id          INTEGER PRIMARY KEY,
    client_ref          TEXT NOT NULL UNIQUE,   -- idempotency key from the browser (P3)
    text                TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 48
                                             AND text NOT GLOB '*[^ -~]*'),  -- printable ASCII
    recipients          TEXT NOT NULL CHECK (json_valid(recipients)),  -- "all" or [dev_id, ...]
    created_at_ms       INTEGER NOT NULL
) STRICT;

-- owner: outbox
CREATE TABLE deliveries (
    delivery_id         INTEGER PRIMARY KEY,
    message_id          INTEGER NOT NULL REFERENCES messages(message_id),
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    cmd_id              INTEGER NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'acknowledged', 'unconfirmed')),
    attempts            INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 8),
    next_attempt_at_ms  INTEGER,
    acked_at_ms         INTEGER,
    ack_result          INTEGER,            -- 0 accepted now, 1 duplicate (S5)
    UNIQUE (message_id, dev_id),
    UNIQUE (dev_id, key_ver, cmd_id)
) STRICT;

-- owner: outbox
CREATE TABLE delivery_attempts (
    attempt_id          INTEGER PRIMARY KEY,
    delivery_id         INTEGER NOT NULL REFERENCES deliveries(delivery_id),
    attempt             INTEGER NOT NULL CHECK (attempt BETWEEN 1 AND 8),
    request_id          TEXT NOT NULL UNIQUE,   -- fl.down.command/1 request_id
    requested_at_ms     INTEGER NOT NULL,
    outcome             TEXT CHECK (outcome IN ('sent', 'failed', 'refused')),  -- NULL until result
    downlink_counter    INTEGER,
    tx_status           INTEGER CHECK (tx_status BETWEEN 0 AND 4),  -- raw TX_RESULT status
    airtime_ms          INTEGER,
    completed_at_ms     INTEGER,
    UNIQUE (delivery_id, attempt)
) STRICT;

-- owner: outbox
CREATE TABLE cmd_ids (
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL CHECK (key_ver BETWEEN 0 AND 65535),
    next_cmd_id         INTEGER NOT NULL DEFAULT 1 CHECK (next_cmd_id BETWEEN 1 AND 65536),
    PRIMARY KEY (dev_id, key_ver)
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- api
-- ---------------------------------------------------------------------------------------------

-- owner: api
CREATE TABLE geofences (
    geofence_id         INTEGER PRIMARY KEY,
    name                TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
    polygon             TEXT NOT NULL,      -- GeoJSON Polygon, WGS 84, [lon, lat] order
    version             INTEGER NOT NULL DEFAULT 1,
    created_at_ms       INTEGER NOT NULL,
    updated_at_ms       INTEGER NOT NULL,
    deleted_at_ms       INTEGER             -- soft delete, so past alerts keep their reference
) STRICT;

-- owner: api
CREATE TABLE sessions (
    token_hash          BLOB PRIMARY KEY CHECK (length(token_hash) = 32),  -- SHA-256 of the token
    created_at_ms       INTEGER NOT NULL,
    last_used_at_ms     INTEGER NOT NULL,   -- idle expiry after 12 h
    expires_at_ms       INTEGER NOT NULL,   -- absolute expiry, created_at_ms + 24 h
    client_addr         TEXT NOT NULL
) STRICT;

-- ---------------------------------------------------------------------------------------------
-- change log
-- ---------------------------------------------------------------------------------------------

-- owner: all writers append; api purges
CREATE TABLE changes (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused, even after purges
    committed_at_ms     INTEGER NOT NULL,
    entity              TEXT NOT NULL,
    entity_key          TEXT NOT NULL,
    op                  TEXT NOT NULL CHECK (op IN ('upsert', 'delete')),
    data                TEXT NOT NULL CHECK (json_valid(data))
) STRICT;

CREATE INDEX changes_committed ON changes (committed_at_ms);
