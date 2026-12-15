-- App-only lookups for the Headway web app.
--
-- queries.sql holds the team's SQL for every scenario, and the screens run those
-- statements as they are written. The statements here cover the few things a
-- screen needs that queries.sql doesn't have. They use the same layout: a
-- "-- name:" line, a purpose, one statement, and values written :name.

-- name: demo_accounts
-- Purpose: The accounts listed on the sign-in page: the first few of each role.
-- Riders with saved stops and a commute come first, so their screens have something to show.
SELECT user_id, email, display_name, role, saved_stops, commutes
FROM (
    SELECT u.user_id, u.email, u.display_name, u.role, c.saved_stops, c.commutes,
           row_number() OVER (PARTITION BY u.role
                              ORDER BY (c.saved_stops > 0 AND c.commutes > 0) DESC, u.user_id) AS rn
    FROM app_user u
    CROSS JOIN LATERAL (
        SELECT (SELECT COUNT(*) FROM saved_stop s WHERE s.user_id = u.user_id) AS saved_stops,
               (SELECT COUNT(*) FROM commute m    WHERE m.user_id = u.user_id) AS commutes
    ) c
) ranked
WHERE rn <= :per_role
ORDER BY CASE role WHEN 'user' THEN 1 WHEN 'planner' THEN 2 ELSE 3 END, user_id;

-- name: route_trips
-- Purpose: The trips of one route that run on a date, so a rider can pick the one that was late (R5).
-- Uses services_on() from queries.sql, the same calendar rule the scenario queries use.
SELECT t.trip_id, t.headsign, t.direction,
       to_char(make_interval(secs => MIN(st.departure_time)), 'HH24:MI') AS starts,
       to_char(make_interval(secs => MAX(st.arrival_time)), 'HH24:MI') AS ends
FROM trip t
JOIN stop_time st ON st.feed_id = t.feed_id AND st.trip_id = t.trip_id
WHERE t.feed_id = :feed_id AND t.route_id = :route_id
  AND (t.feed_id, t.service_id) IN
      (SELECT feed_id, service_id FROM services_on(CAST(:travel_date AS date)))
GROUP BY t.trip_id, t.headsign, t.direction
ORDER BY MIN(st.departure_time), t.trip_id;

-- name: trip_route
-- Purpose: The route and agency of one trip, so R5 can show that route's delay history.
-- A link to R5 names a trip and not its feed, so this looks in every loaded schedule version.
-- One row comes back for each version that has the trip.
SELECT t.feed_id, t.trip_id, t.headsign, r.route_id, r.short_name, r.long_name, r.route_type,
       a.name AS agency
FROM trip t
JOIN route r  ON r.feed_id = t.feed_id AND r.route_id = t.route_id
JOIN agency a ON a.feed_id = r.feed_id AND a.agency_id = r.agency_id
WHERE t.trip_id = :trip_id
ORDER BY t.feed_id;

-- name: stop_details
-- Purpose: One stop's name and code, for a stop reached through the search box on R3.
SELECT feed_id, stop_id, stop_code, name, wheelchair_boarding
FROM stop
WHERE feed_id = :feed_id AND stop_id = :stop_id;

-- name: helper_functions
-- Purpose: Says whether the two functions at the top of queries.sql exist in this database.
SELECT to_regprocedure('services_on(date)')   IS NOT NULL AS services_on,
       to_regprocedure('current_feeds(date)') IS NOT NULL AS current_feeds;
