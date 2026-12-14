-- Password_hash values are test placeholders, NOT real login credentials.

BEGIN;

-- APP_USER: 200 synthetic users (180 riders, 15 planners, 5 admins)
INSERT INTO app_user (email, display_name, role, password_hash)
SELECT
    'headway.test.' || lpad(g::text, 3, '0') || '@example.com',
    'Test User ' || g,
    CASE
        WHEN g <= 180 THEN 'user'
        WHEN g <= 195 THEN 'planner'
        ELSE 'admin'
    END,
    'TEST_ONLY_NO_LOGIN_' || g
FROM generate_series(1, 200) AS g
ON CONFLICT (email) DO NOTHING;

-- SAVED_STOP: 600 rows, three different real stops for each of 180 riders
-- STOP identifiers are selected from the loaded GTFS data
WITH riders AS (
    SELECT user_id,
        row_number() OVER (ORDER BY user_id) AS rider_no
    FROM app_user
    WHERE email LIKE 'headway.test.%@example.com'
    AND role = 'user'
),
numbered_stops AS (
    SELECT feed_id, stop_id,
        row_number() OVER (ORDER BY feed_id, stop_id) AS stop_no
    FROM stop
),
chosen AS (
    SELECT r.user_id, s.feed_id, s.stop_id, r.rider_no, k.n
    FROM riders AS r
    CROSS JOIN generate_series(1, 3) AS k(n)
    JOIN numbered_stops AS s
        ON s.stop_no = ((r.rider_no - 1) * 3 + k.n)
    WHERE r.rider_no <= 180
)
INSERT INTO saved_stop (user_id, feed_id, stop_id, nickname)
SELECT user_id, feed_id, stop_id,
    'Saved stop ' || n || ' for rider ' || rider_no
FROM chosen
ON CONFLICT (user_id, feed_id, stop_id) DO NOTHING;

-- COMMUTE: one journey for each of the first 180 riders.
WITH riders AS (
    SELECT user_id,
        row_number() OVER (ORDER BY user_id) AS rider_no
    FROM app_user
    WHERE email LIKE 'headway.test.%@example.com'
    AND role = 'user'
),
trip_stops AS (
    SELECT st.feed_id,
        st.trip_id,
        (array_agg(st.stop_id ORDER BY st.stop_sequence))[1] AS first_stop,
        (array_agg(st.stop_id ORDER BY st.stop_sequence))[2] AS second_stop,
        row_number() OVER (ORDER BY st.feed_id, st.trip_id) AS trip_no
    FROM stop_time AS st
    GROUP BY st.feed_id, st.trip_id
    HAVING count(*) >= 2
)
INSERT INTO commute (
    user_id, start_feed_id, start_stop_id, end_feed_id, end_stop_id,
    label, earliest_departure, latest_departure
)
SELECT r.user_id, t.feed_id, t.first_stop, t.feed_id, t.second_stop, 'Sample commute ' || r.rider_no,
    TIME '06:00:00', TIME '10:00:00'
FROM riders AS r
JOIN trip_stops AS t ON t.trip_no = r.rider_no
WHERE r.rider_no <= 180
AND NOT EXISTS (
    SELECT 1
    FROM commute AS c
    WHERE c.user_id = r.user_id
    AND c.label = 'Sample commute ' || r.rider_no
);

-- DELAY_REPORT: 5,000 synthetic reports linked to real imported trips.
WITH riders AS (
    SELECT user_id,
        row_number() OVER (ORDER BY user_id) AS rider_no
    FROM app_user
    WHERE email LIKE 'headway.test.%@example.com'
    AND role = 'user'
),
trips AS (
    SELECT feed_id, trip_id,
        row_number() OVER (ORDER BY feed_id, trip_id) AS trip_no
    FROM trip
),
report_rows AS (
    SELECT g AS report_no, r.user_id, t.feed_id, t.trip_id
    FROM generate_series(1, 5000) AS g
    JOIN riders AS r
        ON r.rider_no = ((g - 1) % 180) + 1
    JOIN trips AS t
        ON t.trip_no = ((g - 1) % (SELECT count(*) FROM trips)) + 1
)
INSERT INTO delay_report (
    user_id, feed_id, trip_id, reported_at,
    delay_minutes, crowding_level, comment
)
SELECT user_id, feed_id, trip_id,
    now() - ((report_no % 30) || ' days')::interval,
    report_no % 31,
    ((report_no % 5) + 1)::smallint,
    'Synthetic delay report #' || report_no
FROM report_rows
WHERE NOT EXISTS (
    SELECT 1
    FROM delay_report AS d
    WHERE d.comment = 'Synthetic delay report #' || report_rows.report_no
);

-- 5. SERVICE_ALERT: 40 alerts.
-- The alert rows and their target rows are inserted in the same transaction.
INSERT INTO service_alert (headline, message, severity, starts_at, ends_at)
SELECT
    'Synthetic alert #' || g,
    'Generated test alert for Headway application testing.',
    CASE
        WHEN g % 10 = 0 THEN 'severe'
        WHEN g % 3 = 0 THEN 'warning'
        ELSE 'info'
    END,
    now() - INTERVAL '1 day',
    now() + INTERVAL '7 days'
FROM generate_series(1, 40) AS g
WHERE NOT EXISTS (
    SELECT 1
    FROM service_alert AS a
    WHERE a.headline = 'Synthetic alert #' || g
);

-- 6. ALERT_STOP: 120 links (three real stops for each of the 40 alerts).
-- This replaces the old one-stop-per-alert approach.
WITH alerts AS (
    SELECT alert_id,
        row_number() OVER (ORDER BY alert_id) AS alert_no
    FROM service_alert
    WHERE headline LIKE 'Synthetic alert #%'
),
numbered_stops AS (
    SELECT feed_id, stop_id,
        row_number() OVER (ORDER BY feed_id, stop_id) AS stop_no
    FROM stop
),
links AS (
    SELECT a.alert_id, s.feed_id, s.stop_id
    FROM alerts AS a
    CROSS JOIN generate_series(1, 3) AS k(n)
    JOIN numbered_stops AS s
        ON s.stop_no = ((a.alert_no - 1) * 3 + k.n)
    WHERE a.alert_no <= 40
)
INSERT INTO alert_stop (alert_id, feed_id, stop_id)
SELECT alert_id, feed_id, stop_id
FROM links
ON CONFLICT (alert_id, feed_id, stop_id) DO NOTHING;

-- ALERT_ROUTE: 60 links.
-- Every alert receives one route; the first 20 alerts receive a second route.
WITH alerts AS (
    SELECT alert_id,
        row_number() OVER (ORDER BY alert_id) AS alert_no
    FROM service_alert
    WHERE headline LIKE 'Synthetic alert #%'
),
numbered_routes AS (
    SELECT feed_id, route_id,
        row_number() OVER (ORDER BY feed_id, route_id) AS route_no
    FROM route
),
links AS (
    SELECT a.alert_id, r.feed_id, r.route_id
    FROM alerts AS a
    JOIN numbered_routes AS r ON r.route_no = a.alert_no
    WHERE a.alert_no <= 40

    UNION ALL

    SELECT a.alert_id, r.feed_id, r.route_id
    FROM alerts AS a
    JOIN numbered_routes AS r ON r.route_no = a.alert_no + 40
    WHERE a.alert_no <= 20
)
INSERT INTO alert_route (alert_id, feed_id, route_id)
SELECT alert_id, feed_id, route_id
FROM links
ON CONFLICT (alert_id, feed_id, route_id) DO NOTHING;

COMMIT;

-- Verification: show row counts for all 16 relations.
SELECT 'feed' AS table_name, COUNT(*) AS row_count FROM feed
UNION ALL SELECT 'agency', COUNT(*) FROM agency
UNION ALL SELECT 'route', COUNT(*) FROM route
UNION ALL SELECT 'stop', COUNT(*) FROM stop
UNION ALL SELECT 'service', COUNT(*) FROM service
UNION ALL SELECT 'service_exception', COUNT(*) FROM service_exception
UNION ALL SELECT 'trip', COUNT(*) FROM trip
UNION ALL SELECT 'stop_time', COUNT(*) FROM stop_time
UNION ALL SELECT 'transfer', COUNT(*) FROM transfer
UNION ALL SELECT 'app_user', COUNT(*) FROM app_user
UNION ALL SELECT 'saved_stop', COUNT(*) FROM saved_stop
UNION ALL SELECT 'commute', COUNT(*) FROM commute
UNION ALL SELECT 'delay_report', COUNT(*) FROM delay_report
UNION ALL SELECT 'service_alert', COUNT(*) FROM service_alert
UNION ALL SELECT 'alert_stop', COUNT(*) FROM alert_stop
UNION ALL SELECT 'alert_route', COUNT(*) FROM alert_route
ORDER BY table_name;

-- Verify the synthetic application data against the proposal's target counts.
SELECT 'APP_USER' AS table_name, COUNT(*) AS synthetic_rows
FROM app_user WHERE email LIKE 'headway.test.%@example.com'
UNION ALL
SELECT 'SAVED_STOP', COUNT(*)
FROM saved_stop ss
JOIN app_user u ON u.user_id = ss.user_id
WHERE u.email LIKE 'headway.test.%@example.com'
UNION ALL
SELECT 'COMMUTE', COUNT(*)
FROM commute c
JOIN app_user u ON u.user_id = c.user_id
WHERE u.email LIKE 'headway.test.%@example.com'
AND c.label LIKE 'Sample commute %'
UNION ALL
SELECT 'DELAY_REPORT', COUNT(*)
FROM delay_report WHERE comment LIKE 'Synthetic delay report #%'
UNION ALL
SELECT 'SERVICE_ALERT', COUNT(*)
FROM service_alert WHERE headline LIKE 'Synthetic alert #%'
UNION ALL
SELECT 'ALERT_STOP', COUNT(*)
FROM alert_stop als
JOIN service_alert sa ON sa.alert_id = als.alert_id
WHERE sa.headline LIKE 'Synthetic alert #%'
UNION ALL
SELECT 'ALERT_ROUTE', COUNT(*)
FROM alert_route alr
JOIN service_alert sa ON sa.alert_id = alr.alert_id
WHERE sa.headline LIKE 'Synthetic alert #%'
ORDER BY table_name;
