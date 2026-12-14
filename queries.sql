-- Headway queries (PostgreSQL 16 / Neon).
-- Values written as :name are user input.
-- IDs such as :user_id must come from the logged-in session, not a form field.
-- [COMPLEX]: 3+ tables joined, nested query, and GROUP BY with an aggregate.

---------------------------------------------------------------------------
-- 0. HELPER FUNCTIONS
---------------------------------------------------------------------------

-- name: fn_services_on
-- Purpose: Returns the services that run on a date (the weekly calendar, minus removed
-- dates, plus added dates). Used wherever "what runs today" matters.
CREATE OR REPLACE FUNCTION services_on(p_date date)
RETURNS TABLE (feed_id integer, service_id text) LANGUAGE sql STABLE AS $$
    SELECT s.feed_id, s.service_id
    FROM service s
    WHERE (p_date BETWEEN s.start_date AND s.end_date
           AND (ARRAY[s.mon, s.tue, s.wed, s.thu, s.fri, s.sat, s.sun])[EXTRACT(ISODOW FROM p_date)::int]
           AND NOT EXISTS (SELECT 1 FROM service_exception e
                           WHERE e.feed_id = s.feed_id AND e.service_id = s.service_id
                             AND e.exception_date = p_date AND e.exception_type = 2))
       OR EXISTS (SELECT 1 FROM service_exception e
                  WHERE e.feed_id = s.feed_id AND e.service_id = s.service_id
                    AND e.exception_date = p_date AND e.exception_type = 1)
$$;

-- name: fn_current_feeds
-- Purpose: For each publisher, returns the feed valid on a date (latest load).
CREATE OR REPLACE FUNCTION current_feeds(p_date date)
RETURNS TABLE (feed_id integer) LANGUAGE sql STABLE AS $$
    SELECT DISTINCT ON (f.publisher) f.feed_id
    FROM feed f
    WHERE p_date BETWEEN COALESCE(f.valid_start_date, p_date) AND COALESCE(f.valid_end_date, p_date)
    ORDER BY f.publisher, f.loaded_at DESC, f.feed_id DESC
$$;

---------------------------------------------------------------------------
-- 1. SIMPLE QUERIES (lookups, lists, drop-downs)
---------------------------------------------------------------------------

-- name: list_feeds
-- Purpose: Lists loaded schedule versions so planner can choose one.
SELECT feed_id, publisher, version, valid_start_date, valid_end_date
FROM feed
ORDER BY publisher, loaded_at DESC;

-- name: search_stops
-- Purpose: Lets a rider find a stop by part of its name.
SELECT s.feed_id, s.stop_id, s.stop_code, s.name, s.wheelchair_boarding
FROM stop s, current_feeds(CAST(:travel_date AS date)) c
WHERE s.feed_id = c.feed_id
  AND strpos(lower(s.name), lower(:search_text)) > 0
ORDER BY s.name;

-- name: routes_by_agency
-- Purpose: Lists every route and its agency in one feed (route drop-down).
SELECT a.name AS agency, r.route_id, r.short_name, r.long_name, r.route_type
FROM agency a, route r
WHERE r.feed_id = a.feed_id AND r.agency_id = a.agency_id
  AND a.feed_id = :feed_id
ORDER BY a.name, r.route_id;

-- name: route_count_by_agency
-- Purpose: Compares the size of each agency in each loaded feed.
SELECT f.publisher, f.version, a.name AS agency, COUNT(*) AS routes
FROM feed f, agency a, route r
WHERE a.feed_id = f.feed_id
  AND r.feed_id = a.feed_id AND r.agency_id = a.agency_id
GROUP BY f.feed_id, f.publisher, f.version, a.agency_id, a.name
ORDER BY f.publisher, routes DESC;

-- name: trip_timetable
-- Purpose: Shows the ordered stops and times of one trip.
SELECT st.stop_sequence, s.name,
       to_char(make_interval(secs => st.arrival_time), 'HH24:MI') AS arrives,
       to_char(make_interval(secs => st.departure_time), 'HH24:MI') AS departs
FROM trip t, stop_time st, stop s
WHERE st.feed_id = t.feed_id AND st.trip_id = t.trip_id
  AND s.feed_id = st.feed_id AND s.stop_id = st.stop_id
  AND t.feed_id = :feed_id AND t.trip_id = :trip_id
ORDER BY st.stop_sequence;

-- name: calendar_exceptions_on_date
-- Purpose: Explains holiday changes: which services are added or removed on a date.
SELECT e.feed_id, e.service_id, s.start_date, s.end_date,
       CASE e.exception_type WHEN 1 THEN 'added' ELSE 'removed' END AS change
FROM service s, service_exception e
WHERE e.feed_id = s.feed_id AND e.service_id = s.service_id
  AND e.exception_date = CAST(:travel_date AS date)
ORDER BY e.feed_id, e.service_id;

-- name: find_user_by_email
-- Purpose: Login. The app checks the typed password against the returned hash.
SELECT user_id, email, display_name, role, password_hash
FROM app_user
WHERE lower(email) = lower(:email);

-- name: users_by_role
-- Purpose: Admin summary of accounts per role.
SELECT role, COUNT(*) AS accounts
FROM app_user
GROUP BY role
ORDER BY role;

-- name: my_saved_stops
-- Purpose: Lists the rider's saved stops.
SELECT ss.feed_id, ss.stop_id, ss.nickname, s.name, ss.saved_at
FROM saved_stop ss, stop s
WHERE s.feed_id = ss.feed_id AND s.stop_id = ss.stop_id
  AND ss.user_id = :user_id
ORDER BY ss.saved_at DESC, s.name;

-- name: my_commutes
-- Purpose: Lists the rider's commutes with readable stop names.
SELECT c.commute_id, c.label, a.name AS from_stop, b.name AS to_stop,
       c.earliest_departure, c.latest_departure
FROM commute c, stop a, stop b
WHERE a.feed_id = c.start_feed_id AND a.stop_id = c.start_stop_id
  AND b.feed_id = c.end_feed_id AND b.stop_id = c.end_stop_id
  AND c.user_id = :user_id
ORDER BY c.label;

-- name: my_delay_reports
-- Purpose: Lists the rider's own reports so they can edit or delete them.
SELECT d.report_id, r.short_name AS route, d.trip_id, d.reported_at,
       d.delay_minutes, d.crowding_level, d.comment
FROM delay_report d, trip t, route r
WHERE t.feed_id = d.feed_id AND t.trip_id = d.trip_id
  AND r.feed_id = t.feed_id AND r.route_id = t.route_id
  AND d.user_id = :user_id
ORDER BY d.reported_at DESC;

-- name: list_alerts
-- Purpose: Planner/admin list of alerts with how many stops and routes each affects.
SELECT sa.alert_id, sa.headline, sa.severity, sa.starts_at, sa.ends_at,
       (SELECT COUNT(*) FROM alert_stop x WHERE x.alert_id = sa.alert_id) AS stops,
       (SELECT COUNT(*) FROM alert_route y WHERE y.alert_id = sa.alert_id) AS routes
FROM service_alert sa
ORDER BY sa.starts_at DESC, sa.alert_id;

---------------------------------------------------------------------------
-- 2. RIDER SCENARIOS
---------------------------------------------------------------------------

-- name: r1_next_departures
-- Purpose (R1): Next three departures at each saved stop, respecting the calendar and
-- holidays, including yesterday's trips that run past midnight.
WITH days (service_date, shift) AS (
    VALUES (CAST(:travel_date AS date), 0),
           (CAST(:travel_date AS date) - 1, 86400)
),
departures AS (
    SELECT COALESCE(ss.nickname, s.name) AS stop_label, r.short_name AS route, t.headsign,
           st.departure_time - d.shift AS secs,
           row_number() OVER (PARTITION BY ss.feed_id, ss.stop_id
                              ORDER BY st.departure_time - d.shift) AS n
    FROM days d
    CROSS JOIN saved_stop ss
    JOIN stop s       ON s.feed_id = ss.feed_id AND s.stop_id = ss.stop_id
    JOIN stop_time st ON st.feed_id = ss.feed_id AND st.stop_id = ss.stop_id
    JOIN trip t       ON t.feed_id = st.feed_id AND t.trip_id = st.trip_id
    JOIN route r      ON r.feed_id = t.feed_id AND r.route_id = t.route_id
    WHERE ss.user_id = :user_id
      AND st.pickup_type <> 1
      AND st.departure_time - d.shift >= EXTRACT(EPOCH FROM CAST(:after_time AS time))
      AND (t.feed_id, t.service_id) IN (SELECT feed_id, service_id FROM services_on(d.service_date))
)
SELECT stop_label, route, headsign, to_char(make_interval(secs => secs), 'HH24:MI') AS departs
FROM departures
WHERE n <= 3
ORDER BY stop_label, n;

-- name: r2_commute_trips
-- Purpose (R2): Trips that serve the commute origin before its destination, inside the
-- rider's time window, on the chosen date.
SELECT c.label, r.short_name AS route, t.trip_id, t.headsign,
       to_char(make_interval(secs => a.departure_time), 'HH24:MI') AS departs,
       to_char(make_interval(secs => b.arrival_time), 'HH24:MI') AS arrives
FROM commute c
JOIN stop_time a ON a.feed_id = c.start_feed_id AND a.stop_id = c.start_stop_id
JOIN stop_time b ON b.feed_id = a.feed_id AND b.trip_id = a.trip_id
                AND b.feed_id = c.end_feed_id AND b.stop_id = c.end_stop_id
                AND b.stop_sequence > a.stop_sequence
JOIN trip t      ON t.feed_id = a.feed_id AND t.trip_id = a.trip_id
JOIN route r     ON r.feed_id = t.feed_id AND r.route_id = t.route_id
WHERE c.commute_id = :commute_id AND c.user_id = :user_id
  AND (t.feed_id, t.service_id) IN
      (SELECT feed_id, service_id FROM services_on(CAST(:travel_date AS date)))
  AND a.departure_time BETWEEN COALESCE(EXTRACT(EPOCH FROM c.earliest_departure), 0)
                           AND COALESCE(EXTRACT(EPOCH FROM c.latest_departure), 86399)
ORDER BY a.departure_time;

-- name: r3_cross_agency_transfers  [COMPLEX]
-- Purpose (R3): Stops within walking distance served by an agency that does not serve
-- the chosen stop, with route counts and names.
SELECT n.name AS nearby_stop, tr.distance_m, tr.walk_minutes, a.name AS agency,
       COUNT(DISTINCT r.route_id) AS route_count,
       string_agg(DISTINCT r.short_name, ', ') AS routes
FROM transfer tr
JOIN stop n       ON n.feed_id = tr.to_feed_id AND n.stop_id = tr.to_stop_id
JOIN stop_time st ON st.feed_id = n.feed_id AND st.stop_id = n.stop_id
JOIN trip t       ON t.feed_id = st.feed_id AND t.trip_id = st.trip_id
JOIN route r      ON r.feed_id = t.feed_id AND r.route_id = t.route_id
JOIN agency a     ON a.feed_id = r.feed_id AND a.agency_id = r.agency_id
WHERE tr.from_feed_id = :feed_id AND tr.from_stop_id = :stop_id
  AND a.agency_id NOT IN (
      SELECT r2.agency_id
      FROM stop_time st2
      JOIN trip t2  ON t2.feed_id = st2.feed_id AND t2.trip_id = st2.trip_id
      JOIN route r2 ON r2.feed_id = t2.feed_id AND r2.route_id = t2.route_id
      WHERE st2.feed_id = :feed_id AND st2.stop_id = :stop_id)
GROUP BY n.feed_id, n.stop_id, n.name, tr.distance_m, tr.walk_minutes, a.agency_id, a.name
ORDER BY tr.walk_minutes, tr.distance_m, a.name;

-- name: r4_my_active_alerts  [COMPLEX]
-- Purpose (R4): Alerts in effect now that touch a saved stop or a route serving one.
SELECT sa.alert_id, sa.severity, sa.headline, sa.message, sa.ends_at,
       string_agg(x.affected, ', ' ORDER BY x.affected) AS affects
FROM service_alert sa
JOIN (
    SELECT als.alert_id, 'Stop ' || s.name AS affected
    FROM alert_stop als
    JOIN saved_stop ss ON ss.feed_id = als.feed_id AND ss.stop_id = als.stop_id
    JOIN stop s        ON s.feed_id = als.feed_id AND s.stop_id = als.stop_id
    WHERE ss.user_id = :user_id
    UNION
    SELECT ar.alert_id, 'Route ' || r.short_name
    FROM alert_route ar
    JOIN route r ON r.feed_id = ar.feed_id AND r.route_id = ar.route_id
    WHERE (ar.feed_id, ar.route_id) IN (
        SELECT t.feed_id, t.route_id
        FROM saved_stop ss
        JOIN stop_time st ON st.feed_id = ss.feed_id AND st.stop_id = ss.stop_id
        JOIN trip t       ON t.feed_id = st.feed_id AND t.trip_id = st.trip_id
        WHERE ss.user_id = :user_id)
) x ON x.alert_id = sa.alert_id
WHERE now() BETWEEN COALESCE(sa.starts_at, now()) AND COALESCE(sa.ends_at, now())
GROUP BY sa.alert_id
ORDER BY CASE sa.severity WHEN 'severe' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, sa.alert_id;

-- name: r5_monthly_route_delays  [COMPLEX]
-- Purpose (R5): Monthly count, average and maximum reported delay for a route, across
-- all schedule versions from the same publisher.
SELECT to_char(date_trunc('month', d.reported_at), 'YYYY-MM') AS month,
       a.name AS agency, r.short_name AS route,
       COUNT(*) AS reports,
       ROUND(AVG(d.delay_minutes), 1) AS avg_delay,
       MAX(d.delay_minutes) AS max_delay
FROM delay_report d
JOIN trip t   ON t.feed_id = d.feed_id AND t.trip_id = d.trip_id
JOIN route r  ON r.feed_id = t.feed_id AND r.route_id = t.route_id
JOIN agency a ON a.feed_id = r.feed_id AND a.agency_id = r.agency_id
WHERE r.route_id = :route_id
  AND r.feed_id IN (SELECT feed_id FROM feed
                    WHERE publisher = (SELECT publisher FROM feed WHERE feed_id = :feed_id))
  AND d.delay_minutes IS NOT NULL
GROUP BY date_trunc('month', d.reported_at), a.name, r.short_name
ORDER BY month DESC;

---------------------------------------------------------------------------
-- 3. PLANNER SCENARIOS
---------------------------------------------------------------------------

-- name: p1_transfer_hubs  [COMPLEX]
-- Purpose (P1): Ranks stops by routes and agencies reachable there or by a short walk.
WITH reach AS (
    SELECT feed_id, stop_id, feed_id AS via_feed, stop_id AS via_stop
    FROM stop
    WHERE feed_id IN (SELECT feed_id FROM current_feeds(CAST(:travel_date AS date)))
    UNION
    SELECT from_feed_id, from_stop_id, to_feed_id, to_stop_id
    FROM transfer
    WHERE from_feed_id IN (SELECT feed_id FROM current_feeds(CAST(:travel_date AS date)))
),
served AS (
    SELECT DISTINCT st.feed_id, st.stop_id, r.route_id, r.agency_id
    FROM stop_time st
    JOIN trip t  ON t.feed_id = st.feed_id AND t.trip_id = st.trip_id
    JOIN route r ON r.feed_id = t.feed_id AND r.route_id = t.route_id
)
SELECT s.feed_id, s.stop_id, s.name,
       COUNT(DISTINCT (v.feed_id, v.route_id)) AS routes,
       COUNT(DISTINCT v.agency_id) AS agencies
FROM reach h
JOIN stop s   ON s.feed_id = h.feed_id AND s.stop_id = h.stop_id
JOIN served v ON v.feed_id = h.via_feed AND v.stop_id = h.via_stop
GROUP BY s.feed_id, s.stop_id, s.name
HAVING COUNT(DISTINCT (v.feed_id, v.route_id)) >= :min_routes
ORDER BY agencies DESC, routes DESC, s.name
LIMIT :max_rows;

-- name: p2_trips_per_hour  [COMPLEX]
-- Purpose (P2): Trips starting in each hour, by route, on a chosen weekday.
-- Leave route_id NULL to see all routes.
SELECT a.name AS agency, r.short_name AS route, ts.start_secs / 3600 AS service_hour,
       COUNT(*) AS trips
FROM (SELECT feed_id, trip_id, MIN(departure_time) AS start_secs
      FROM stop_time
      GROUP BY feed_id, trip_id) ts
JOIN trip t   ON t.feed_id = ts.feed_id AND t.trip_id = ts.trip_id
JOIN route r  ON r.feed_id = t.feed_id AND r.route_id = t.route_id
JOIN agency a ON a.feed_id = r.feed_id AND a.agency_id = r.agency_id
WHERE t.feed_id IN (SELECT feed_id FROM current_feeds(CAST(:travel_date AS date)))
  AND (t.feed_id, t.service_id) IN
      (SELECT feed_id, service_id FROM services_on(CAST(:travel_date AS date)))
  AND (CAST(:route_id AS text) IS NULL OR r.route_id = CAST(:route_id AS text))
GROUP BY a.name, r.feed_id, r.route_id, r.short_name, ts.start_secs / 3600
ORDER BY r.route_id, service_hour;

-- name: p3_service_span  [COMPLEX]
-- Purpose (P3): First and last trip start time for each route by day type.
SELECT r.short_name AS route, dt.day_type,
       to_char(make_interval(secs => MIN(st.departure_time)), 'HH24:MI') AS first_trip,
       to_char(make_interval(secs => MAX(st.departure_time)), 'HH24:MI') AS last_trip
FROM route r
JOIN trip t       ON t.feed_id = r.feed_id AND t.route_id = r.route_id
JOIN service sv   ON sv.feed_id = t.feed_id AND sv.service_id = t.service_id
JOIN stop_time st ON st.feed_id = t.feed_id AND st.trip_id = t.trip_id
CROSS JOIN LATERAL (VALUES
    ('Weekday',  sv.mon OR sv.tue OR sv.wed OR sv.thu OR sv.fri),
    ('Saturday', sv.sat),
    ('Sunday',   sv.sun)) AS dt (day_type, runs)
WHERE r.feed_id = :feed_id AND dt.runs
  AND st.stop_sequence = (SELECT MIN(x.stop_sequence) FROM stop_time x
                          WHERE x.feed_id = st.feed_id AND x.trip_id = st.trip_id)
GROUP BY r.route_id, r.short_name, dt.day_type
ORDER BY r.route_id, dt.day_type;

-- name: p4_weekday_only_stops  [COMPLEX]
-- Purpose (P4): Per agency, how many stops are served on weekdays but never on weekends.
WITH served AS (
    SELECT DISTINCT r.agency_id, st.stop_id,
           (sv.mon OR sv.tue OR sv.wed OR sv.thu OR sv.fri) AS weekday,
           (sv.sat OR sv.sun) AS weekend
    FROM stop_time st
    JOIN trip t     ON t.feed_id = st.feed_id AND t.trip_id = st.trip_id
    JOIN route r    ON r.feed_id = t.feed_id AND r.route_id = t.route_id
    JOIN service sv ON sv.feed_id = t.feed_id AND sv.service_id = t.service_id
    WHERE st.feed_id = :feed_id
)
SELECT a.name AS agency, COUNT(g.stop_id) AS weekday_only_stops
FROM agency a
LEFT JOIN (
    SELECT agency_id, stop_id FROM served WHERE weekday
    EXCEPT
    SELECT agency_id, stop_id FROM served WHERE weekend
) g ON g.agency_id = a.agency_id
WHERE a.feed_id = :feed_id
GROUP BY a.agency_id, a.name
ORDER BY weekday_only_stops DESC, a.name;

-- name: p5_peak_delay_ranking  [COMPLEX]
-- Purpose (P5): Ranks routes by average reported delay for trips that start in a chosen
-- peak window, ignoring routes with too few reports.
SELECT f.publisher, r.short_name AS route, COUNT(*) AS reports,
       ROUND(AVG(d.delay_minutes), 2) AS avg_delay
FROM delay_report d
JOIN trip t  ON t.feed_id = d.feed_id AND t.trip_id = d.trip_id
JOIN route r ON r.feed_id = t.feed_id AND r.route_id = t.route_id
JOIN feed f  ON f.feed_id = r.feed_id
WHERE d.delay_minutes IS NOT NULL
  AND (SELECT MIN(st.departure_time) FROM stop_time st
       WHERE st.feed_id = t.feed_id AND st.trip_id = t.trip_id)
      BETWEEN EXTRACT(EPOCH FROM CAST(:peak_start AS time))
          AND EXTRACT(EPOCH FROM CAST(:peak_end AS time))
GROUP BY f.publisher, r.route_id, r.short_name
HAVING COUNT(*) >= :min_reports
ORDER BY avg_delay DESC, reports DESC;

-- name: p6_compare_feeds  [COMPLEX]
-- Purpose (P6): Trips per route on a weekday in the current feed versus a future feed.
WITH counts AS (
    SELECT t.feed_id, t.route_id, COUNT(*) AS trips
    FROM trip t
    WHERE (t.feed_id = :old_feed_id AND (t.feed_id, t.service_id) IN
              (SELECT feed_id, service_id FROM services_on(CAST(:old_date AS date))))
       OR (t.feed_id = :new_feed_id AND (t.feed_id, t.service_id) IN
              (SELECT feed_id, service_id FROM services_on(CAST(:new_date AS date))))
    GROUP BY t.feed_id, t.route_id
),
compared AS (
    SELECT route_id,
           COALESCE(o.trips, 0) AS old_trips,
           COALESCE(n.trips, 0) AS new_trips,
           COALESCE(n.feed_id, o.feed_id) AS feed_id
    FROM (SELECT * FROM counts WHERE feed_id = :old_feed_id) o
    FULL JOIN (SELECT * FROM counts WHERE feed_id = :new_feed_id) n USING (route_id)
)
SELECT r.short_name AS route, a.name AS agency, c.old_trips, c.new_trips,
       CASE WHEN c.old_trips = 0 THEN 'added'
            WHEN c.new_trips = 0 THEN 'removed'
            WHEN c.new_trips > c.old_trips THEN 'increased'
            WHEN c.new_trips < c.old_trips THEN 'reduced'
            ELSE 'unchanged' END AS change
FROM compared c
JOIN route r  ON r.feed_id = c.feed_id AND r.route_id = c.route_id
JOIN agency a ON a.feed_id = r.feed_id AND a.agency_id = r.agency_id
ORDER BY abs(c.new_trips - c.old_trips) DESC, r.route_id;

---------------------------------------------------------------------------
-- 4. CREATE / UPDATE / DELETE  (schedule tables are read-only in the app)
---------------------------------------------------------------------------

-- name: create_user
-- Purpose: Sign-up. New accounts are always riders.
INSERT INTO app_user (email, display_name, password_hash)
VALUES (:email, :display_name, :password_hash)
RETURNING user_id;

-- name: update_profile
-- Purpose: A user changes their display name or email.
UPDATE app_user SET display_name = :display_name, email = :email
WHERE user_id = :user_id;

-- name: change_user_role
-- Purpose: An admin promotes or demotes an account.
UPDATE app_user SET role = :role
WHERE user_id = :target_user_id
  AND EXISTS (SELECT 1 FROM app_user WHERE user_id = :user_id AND role = 'admin');

-- name: delete_account
-- Purpose: Removes a user; saved stops, commutes and reports cascade.
DELETE FROM app_user WHERE user_id = :user_id;

-- name: save_stop
-- Purpose: Saves a stop; saving it again just renames it.
INSERT INTO saved_stop (user_id, feed_id, stop_id, nickname)
VALUES (:user_id, :feed_id, :stop_id, :nickname)
ON CONFLICT (user_id, feed_id, stop_id) DO UPDATE SET nickname = EXCLUDED.nickname;

-- name: rename_saved_stop
-- Purpose: Changes a saved stop's nickname.
UPDATE saved_stop SET nickname = :nickname
WHERE user_id = :user_id AND feed_id = :feed_id AND stop_id = :stop_id;

-- name: delete_saved_stop
-- Purpose: Removes a saved stop.
DELETE FROM saved_stop
WHERE user_id = :user_id AND feed_id = :feed_id AND stop_id = :stop_id;

-- name: create_commute
-- Purpose: Adds a commute between two different stops.
INSERT INTO commute (user_id, start_feed_id, start_stop_id, end_feed_id, end_stop_id,
                     label, earliest_departure, latest_departure)
VALUES (:user_id, :start_feed_id, :start_stop_id, :end_feed_id, :end_stop_id,
        :label, :earliest_departure, :latest_departure)
RETURNING commute_id;

-- name: update_commute
-- Purpose: Changes a commute's name or time window.
UPDATE commute
SET label = :label, earliest_departure = :earliest_departure,
    latest_departure = :latest_departure
WHERE commute_id = :commute_id AND user_id = :user_id;

-- name: delete_commute
-- Purpose: Removes a commute.
DELETE FROM commute WHERE commute_id = :commute_id AND user_id = :user_id;

-- name: create_delay_report
-- Purpose: A rider reports delay and crowding for a trip.
INSERT INTO delay_report (user_id, feed_id, trip_id, delay_minutes, crowding_level, comment)
VALUES (:user_id, :feed_id, :trip_id, :delay_minutes, :crowding_level, :comment)
RETURNING report_id;

-- name: update_delay_report
-- Purpose: A rider corrects their own report.
UPDATE delay_report
SET delay_minutes = :delay_minutes, crowding_level = :crowding_level, comment = :comment
WHERE report_id = :report_id AND user_id = :user_id;

-- name: delete_delay_report
-- Purpose: A rider withdraws their own report.
DELETE FROM delay_report WHERE report_id = :report_id AND user_id = :user_id;

-- name: create_alert
-- Purpose: Publishes an alert with its first stop and/or route in one statement, so an
-- alert is never saved without a target. Pass NULL for the target not used.
WITH new_alert AS (
    INSERT INTO service_alert (headline, message, severity, starts_at, ends_at)
    SELECT CAST(:headline AS text), CAST(:message AS text), CAST(:severity AS text),
           CAST(:starts_at AS timestamptz), CAST(:ends_at AS timestamptz)
    WHERE CAST(:severity AS text) IN ('info', 'warning', 'severe')
      AND (CAST(:stop_id AS text) IS NOT NULL OR CAST(:route_id AS text) IS NOT NULL)
    RETURNING alert_id
),
new_stop AS (
    INSERT INTO alert_stop (alert_id, feed_id, stop_id)
    SELECT alert_id, CAST(:feed_id AS integer), CAST(:stop_id AS text)
    FROM new_alert WHERE CAST(:stop_id AS text) IS NOT NULL
),
new_route AS (
    INSERT INTO alert_route (alert_id, feed_id, route_id)
    SELECT alert_id, CAST(:feed_id AS integer), CAST(:route_id AS text)
    FROM new_alert WHERE CAST(:route_id AS text) IS NOT NULL
)
SELECT alert_id FROM new_alert;

-- name: update_alert
-- Purpose: Edits the text, severity or end time of an alert.
UPDATE service_alert
SET headline = :headline, message = :message, severity = :severity, ends_at = :ends_at
WHERE alert_id = :alert_id;

-- name: add_alert_stop
-- Purpose: Adds another affected stop to an alert.
INSERT INTO alert_stop (alert_id, feed_id, stop_id)
VALUES (:alert_id, :feed_id, :stop_id)
ON CONFLICT DO NOTHING;

-- name: add_alert_route
-- Purpose: Adds another affected route to an alert.
INSERT INTO alert_route (alert_id, feed_id, route_id)
VALUES (:alert_id, :feed_id, :route_id)
ON CONFLICT DO NOTHING;

-- name: remove_alert_stop
-- Purpose: Removes an affected stop, unless it is the alert's only target.
DELETE FROM alert_stop
WHERE alert_id = :alert_id AND feed_id = :feed_id AND stop_id = :stop_id
  AND (SELECT COUNT(*) FROM alert_stop WHERE alert_id = :alert_id)
    + (SELECT COUNT(*) FROM alert_route WHERE alert_id = :alert_id) > 1;

-- name: remove_alert_route
-- Purpose: Removes an affected route, unless it is the alert's only target.
DELETE FROM alert_route
WHERE alert_id = :alert_id AND feed_id = :feed_id AND route_id = :route_id
  AND (SELECT COUNT(*) FROM alert_stop WHERE alert_id = :alert_id)
    + (SELECT COUNT(*) FROM alert_route WHERE alert_id = :alert_id) > 1;

-- name: delete_alert
-- Purpose: Deletes an alert; its stop and route links cascade.
DELETE FROM service_alert WHERE alert_id = :alert_id;
