-- Retain separate alerts when a 16-bit event ID is reused after the retry horizon.
ALTER TABLE alerts RENAME TO alerts_v1;
DROP INDEX alerts_active;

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

INSERT INTO alerts SELECT * FROM alerts_v1;
DROP TABLE alerts_v1;
CREATE INDEX alerts_active ON alerts (cleared_at_ms) WHERE cleared_at_ms IS NULL;
CREATE UNIQUE INDEX alerts_active_event ON alerts (dev_id, key_ver, event_id)
    WHERE cleared_at_ms IS NULL AND event_id IS NOT NULL;
