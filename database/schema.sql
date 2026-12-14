-- the table statements should go here.

-------
-- Table Create Queries
-------

-- Creation of traffic entity related tables --

-- apparantly there is a naming/capitalization convention that transit systems follow
-- called gtfs (different from gtfo), which we try to follow here 

CREATE TABLE IF NOT EXISTS feed (
    feed_id          SERIAL PRIMARY KEY,
    publisher        TEXT,
    version          TEXT,
    loaded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- flattened from the Valid_period composite attribute
    valid_start_date DATE,   
    valid_end_date   DATE,
    CHECK (valid_end_date >= valid_start_date)
);

CREATE TABLE IF NOT EXISTS agency (
    feed_id   INTEGER NOT NULL REFERENCES feed(feed_id) ON DELETE CASCADE,
    agency_id TEXT    NOT NULL,
    name      TEXT    NOT NULL,
    url       TEXT,
    timezone  TEXT    NOT NULL,
    phone     TEXT,
    PRIMARY KEY (feed_id, agency_id)
);

-- R: OPERATES (AGENCY 1:N ROUTE) -- agency_id is NOT NULL (total participation)
CREATE TABLE IF NOT EXISTS route (
    feed_id    INTEGER NOT NULL,
    route_id   TEXT    NOT NULL,
    agency_id  TEXT    NOT NULL,
    short_name TEXT,
    long_name  TEXT,
    route_type INTEGER NOT NULL,
        CHECK (route_type IN (0, 1, 2, 3, 4, 5, 6, 7, 11, 12)),
    color      TEXT,
        CHECK (color IS NULL OR color ~ '^[0-9A-Fa-f]{6}$'),
    PRIMARY KEY (feed_id, route_id),
    -- feed_id composite w/ agency FK allows both route/agency in the same feed
    FOREIGN KEY (feed_id, agency_id)
        REFERENCES agency(feed_id, agency_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stop (
    feed_id             INTEGER NOT NULL REFERENCES feed(feed_id) ON DELETE CASCADE,
    stop_id             TEXT    NOT NULL,
    stop_code           TEXT,
    name                TEXT    NOT NULL,
    wheelchair_boarding SMALLINT NOT NULL DEFAULT 0
        -- 0 unknown, 1 yes, 2 no
        CHECK (wheelchair_boarding IN (0, 1, 2)),   
    latitude            DOUBLE PRECISION CHECK (latitude  BETWEEN  -90 AND  90),
    longitude           DOUBLE PRECISION CHECK (longitude BETWEEN -180 AND 180),
    PRIMARY KEY (feed_id, stop_id)
);

CREATE TABLE IF NOT EXISTS service (
    feed_id    INTEGER NOT NULL REFERENCES feed(feed_id) ON DELETE CASCADE,
    service_id TEXT    NOT NULL,
    start_date DATE    NOT NULL,
    end_date   DATE    NOT NULL,
    -- flattened from Runs_on, composite attribute
    mon BOOLEAN NOT NULL DEFAULT FALSE,   
    tue BOOLEAN NOT NULL DEFAULT FALSE,
    wed BOOLEAN NOT NULL DEFAULT FALSE,
    thu BOOLEAN NOT NULL DEFAULT FALSE,
    fri BOOLEAN NOT NULL DEFAULT FALSE,
    sat BOOLEAN NOT NULL DEFAULT FALSE,
    sun BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (feed_id, service_id),
    CHECK (end_date >= start_date)
);

-- joint create for 2 relations:
-- R_1: RUN_OF (ROUTE 1:N TRIP),  R_2: FOLLOWS (SERVICE 1:N TRIP) -- both NOT NULL.
-- Duration is derived from the first and last stop times, not stored as a value.
CREATE TABLE IF NOT EXISTS trip (
    feed_id               INTEGER  NOT NULL,
    trip_id               TEXT     NOT NULL,
    route_id              TEXT     NOT NULL,
    service_id            TEXT     NOT NULL,
    direction             SMALLINT CHECK (direction IN (0, 1)),
    headsign              TEXT,
    wheelchair_accessible SMALLINT NOT NULL DEFAULT 0
        CHECK (wheelchair_accessible IN (0, 1, 2)),
    PRIMARY KEY (feed_id, trip_id),
    FOREIGN KEY (feed_id, route_id)
        REFERENCES route(feed_id, route_id) ON DELETE CASCADE,
    FOREIGN KEY (feed_id, service_id)
        REFERENCES service(feed_id, service_id) ON DELETE CASCADE
);

-- R: AT (STOP 1:N STOP_TIME)
CREATE TABLE IF NOT EXISTS stop_time (
    feed_id        INTEGER  NOT NULL,
    trip_id        TEXT     NOT NULL,
    stop_sequence  INTEGER  NOT NULL CHECK (stop_sequence >= 0),
    stop_id        TEXT     NOT NULL,
    -- counted in seconds because service-day start
    arrival_time   INTEGER  CHECK (arrival_time   >= 0),   
    departure_time INTEGER  CHECK (departure_time >= 0),
    pickup_type    SMALLINT NOT NULL DEFAULT 0 CHECK (pickup_type   IN (0, 1, 2, 3)),
    drop_off_type  SMALLINT NOT NULL DEFAULT 0 CHECK (drop_off_type IN (0, 1, 2, 3)),
    PRIMARY KEY (feed_id, trip_id, stop_sequence),
    FOREIGN KEY (feed_id, trip_id)
        REFERENCES trip(feed_id, trip_id) ON DELETE CASCADE,
    FOREIGN KEY (feed_id, stop_id)
        REFERENCES stop(feed_id, stop_id) ON DELETE CASCADE,
    CHECK (departure_time >= arrival_time)
);

CREATE TABLE IF NOT EXISTS service_exception (
    feed_id        INTEGER  NOT NULL,
    service_id     TEXT     NOT NULL,
    exception_date DATE     NOT NULL,
    -- 1 added, 2 removed
    exception_type SMALLINT NOT NULL CHECK (exception_type IN (1, 2)),   
    PRIMARY KEY (feed_id, service_id, exception_date),
    FOREIGN KEY (feed_id, service_id)
        REFERENCES service(feed_id, service_id) ON DELETE CASCADE
);

-- R: TRANSFER (STOP M:N STOP)
-- ER diagram note 4 says states pair stops within 400 m;
-- the following does not enforce this, to add this feature
-- just add 'CHECK (distance_m <= 400)' into the CHECK
-- statements below to enforce via db constraints
CREATE TABLE IF NOT EXISTS transfer (
    from_feed_id INTEGER NOT NULL,
    from_stop_id TEXT    NOT NULL,
    to_feed_id   INTEGER NOT NULL,
    to_stop_id   TEXT    NOT NULL,
    distance_m   INTEGER CHECK (distance_m >= 0),
    walk_minutes INTEGER CHECK (walk_minutes >= 0),
    PRIMARY KEY (from_feed_id, from_stop_id, to_feed_id, to_stop_id),
    FOREIGN KEY (from_feed_id, from_stop_id)
        REFERENCES stop(feed_id, stop_id) ON DELETE CASCADE,
    FOREIGN KEY (to_feed_id, to_stop_id)
        REFERENCES stop(feed_id, stop_id) ON DELETE CASCADE,
    CHECK ((from_feed_id, from_stop_id) <> (to_feed_id, to_stop_id))
);

-- Creation of App operation related tables --

CREATE TABLE IF NOT EXISTS app_user (
    user_id       SERIAL PRIMARY KEY,
    -- email was a CK in the ER diagram
    email         TEXT NOT NULL UNIQUE,   
    display_name  TEXT,
    role          TEXT NOT NULL DEFAULT 'user',
        CHECK (role IN ('user', 'planner', 'admin')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    password_hash TEXT NOT NULL
);

-- 3 ER relationships
-- R_1: PLANS, R_2: STARTS_AT, R_3: ENDS_AT -- all NOT NULL.
-- R_1: (APP_USER 1:N COMMUTE), R_2 & R_3: (STOP 1:N COMMUTE) 
-- Stops intentionally do NOT CASCADE so a stop that is still used by a
-- commute cannot be removed by accident.
CREATE TABLE IF NOT EXISTS commute (
    commute_id         SERIAL PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
    start_feed_id      INTEGER NOT NULL,
    start_stop_id      TEXT    NOT NULL,
    end_feed_id        INTEGER NOT NULL,
    end_stop_id        TEXT    NOT NULL,
    label              TEXT,
    earliest_departure TIME,
    latest_departure   TIME,
    FOREIGN KEY (start_feed_id, start_stop_id) REFERENCES stop(feed_id, stop_id),
    FOREIGN KEY (end_feed_id,   end_stop_id)   REFERENCES stop(feed_id, stop_id)
);

-- joint create for 2 ER relations
-- R_1: FILES (APP_USER 1:N DELAY_REPORT) R_2: REPORTS_ON (TRIP 1:N DELAY_REPORT) -- both NOT NULL.
CREATE TABLE IF NOT EXISTS delay_report (
    report_id      SERIAL PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
    feed_id        INTEGER NOT NULL,
    trip_id        TEXT    NOT NULL,
    reported_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    delay_minutes INTEGER
        CHECK (delay_minutes IS NULL OR delay_minutes >= 0),
    crowding_level SMALLINT
        CHECK (crowding_level IS NULL OR crowding_level BETWEEN 1 AND 5),
    comment        TEXT,
    FOREIGN KEY (feed_id, trip_id)
        REFERENCES trip(feed_id, trip_id) ON DELETE CASCADE
);

-- MATCH FULL prevents a half filled pair from skipping FK checks
CREATE TABLE IF NOT EXISTS service_alert (
    alert_id      SERIAL PRIMARY KEY,
    headline      TEXT NOT NULL,
    message       TEXT,
    severity      TEXT,
    starts_at     TIMESTAMPTZ,
    ends_at       TIMESTAMPTZ,
    CHECK (ends_at >= starts_at)
);

-- Stores the stops affected by each service alert
CREATE TABLE IF NOT EXISTS alert_stop (
    alert_id INTEGER NOT NULL
    REFERENCES service_alert(alert_id) ON DELETE CASCADE,
    feed_id INTEGER NOT NULL,
    stop_id TEXT NOT NULL,
    PRIMARY KEY (alert_id, feed_id, stop_id),
    FOREIGN KEY (feed_id, stop_id)
    REFERENCES stop(feed_id, stop_id) ON DELETE CASCADE
);

-- Stores the routes affected by each service alert
CREATE TABLE IF NOT EXISTS alert_route (
    alert_id INTEGER NOT NULL
    REFERENCES service_alert(alert_id) ON DELETE CASCADE,
    feed_id INTEGER NOT NULL,
    route_id TEXT NOT NULL,
    PRIMARY KEY (alert_id, feed_id, route_id),
    FOREIGN KEY (feed_id, route_id)
    REFERENCES route(feed_id, route_id) ON DELETE CASCADE
);

-- R: SAVES (APP_USER M:N STOP)
CREATE TABLE IF NOT EXISTS saved_stop (
    user_id  INTEGER NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
    feed_id  INTEGER NOT NULL,
    stop_id  TEXT    NOT NULL,
    nickname TEXT,
    saved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, feed_id, stop_id),
    FOREIGN KEY (feed_id, stop_id)
        REFERENCES stop(feed_id, stop_id) ON DELETE CASCADE
);

-- Indexes for the most commonly joined FK
-- PostgreSQL makes us do this manually

CREATE INDEX IF NOT EXISTS idx_trip_route       ON trip (feed_id, route_id);
CREATE INDEX IF NOT EXISTS idx_trip_service     ON trip (feed_id, service_id);
CREATE INDEX IF NOT EXISTS idx_stop_time_stop   ON stop_time (feed_id, stop_id);
CREATE INDEX IF NOT EXISTS idx_commute_user     ON commute (user_id);
CREATE INDEX IF NOT EXISTS idx_delay_report_trip ON delay_report (feed_id, trip_id);
CREATE INDEX IF NOT EXISTS idx_alert_stop_target ON alert_stop(feed_id, stop_id);
CREATE INDEX IF NOT EXISTS idx_alert_route_target ON alert_route(feed_id, route_id);
