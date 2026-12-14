-- seeds_gtfs.sql : synthetic transit (GTFS-style) data for Headway.
-- RUN THIS FIRST, then the app-data seed (users, saved stops, delay reports, alerts).
-- Safe to re-run: every insert skips rows that already exist.
--
-- What it creates (all deterministic, no random values):
--   1 feed, 3 agencies, 60 routes, 600 stops (a 24 x 25 grid), 3 services,
--   12 service exceptions (holidays), 480 trips (8 per route),
--   3,840 stop_time rows (8 stops per trip), 580 walking transfers.
--
-- Route layout: odd-numbered routes run along a row of the stop grid and
-- even-numbered routes run along a column, so routes cross and share stops.
-- That gives interesting results for joins, GROUP BY and nested queries.

BEGIN;

-- 1. FEED
INSERT INTO feed (publisher, version, valid_start_date, valid_end_date)
SELECT 'Headway Demo Transit (synthetic data)', 'demo-1', DATE '2026-01-01', DATE '2027-12-31'
WHERE NOT EXISTS (SELECT 1 FROM feed WHERE version = 'demo-1');

-- 2. AGENCY
INSERT INTO agency (feed_id, agency_id, name, url, timezone, phone)
SELECT f.feed_id, a.agency_id, a.name, a.url, 'America/Los_Angeles', a.phone
FROM (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f
CROSS JOIN (VALUES
    ('MET', 'Metro Transit',    'https://example.com/metro',    '555-0101'),
    ('RGN', 'Regional Express', 'https://example.com/regional', '555-0102'),
    ('HBR', 'Harbor Ferries',   'https://example.com/harbor',   '555-0103')
) AS a(agency_id, name, url, phone)
ON CONFLICT DO NOTHING;

-- 3. ROUTE: R01-R60
--    R01-R40 Metro bus (3), R41-R46 Regional bus (3), R47-R50 Regional rail (2),
--    R51-R56 Metro streetcar (0), R57-R60 Harbor ferry (4)
INSERT INTO route (feed_id, route_id, agency_id, short_name, long_name, route_type, color)
SELECT f.feed_id,
    'R' || lpad(n::text, 2, '0'),
    CASE WHEN n BETWEEN 41 AND 50 THEN 'RGN'
         WHEN n >= 57              THEN 'HBR'
         ELSE 'MET' END,
    n::text,
    'Downtown to ' ||
        (ARRAY['Northgate','Eastside','Riverside','Hillcrest','Lakeview',
               'Harborview','Westwood','Parkside','Fairview','Midtown',
               'Ridgemont','Oakdale','Brookfield','Stonebridge','Summit',
               'Meadowbrook','Cedar Heights','Bayfront','Millwood','Sunset Hills'])[((n - 1) % 20) + 1] ||
        CASE WHEN n <= 20 THEN '' WHEN n <= 40 THEN ' (Crosstown)' ELSE ' (Express)' END,
    CASE WHEN n BETWEEN 47 AND 50 THEN 2
         WHEN n BETWEEN 51 AND 56 THEN 0
         WHEN n >= 57             THEN 4
         ELSE 3 END,
    substr(md5('route' || n), 1, 6)
FROM (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f
CROSS JOIN generate_series(1, 60) AS n
ON CONFLICT DO NOTHING;

-- 4. STOP: S001-S600 on a grid (24 columns x 25 rows)
INSERT INTO stop (feed_id, stop_id, stop_code, name, wheelchair_boarding, latitude, longitude)
SELECT f.feed_id,
    'S' || lpad(g::text, 3, '0'),
    (10000 + g)::text,
    (ARRAY['Maple','Oak','Cedar','Pine','Elm','Birch','Willow','Aspen',
           'Spruce','Alder','Cherry','Laurel','Hawthorn','Juniper','Sycamore','Magnolia',
           'Poplar','Hickory','Chestnut','Dogwood','Redwood','Hemlock','Linden','Walnut'])[((g - 1) % 24) + 1]
        || ' St & Ave ' || (((g - 1) / 24) + 1),
    CASE WHEN g % 10 = 0 THEN 2 WHEN g % 7 = 0 THEN 0 ELSE 1 END,
    47.5000 + ((g - 1) / 24) * 0.0035,
    -122.4000 + ((g - 1) % 24) * 0.0040
FROM (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f
CROSS JOIN generate_series(1, 600) AS g
ON CONFLICT DO NOTHING;

-- 5. SERVICE: weekday, Saturday, Sunday calendars
INSERT INTO service (feed_id, service_id, start_date, end_date, mon, tue, wed, thu, fri, sat, sun)
SELECT f.feed_id, s.service_id, DATE '2026-01-01', DATE '2027-12-31',
       s.mon, s.tue, s.wed, s.thu, s.fri, s.sat, s.sun
FROM (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f
CROSS JOIN (VALUES
    ('WKDY', TRUE,  TRUE,  TRUE,  TRUE,  TRUE,  FALSE, FALSE),
    ('SAT',  FALSE, FALSE, FALSE, FALSE, FALSE, TRUE,  FALSE),
    ('SUN',  FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE)
) AS s(service_id, mon, tue, wed, thu, fri, sat, sun)
ON CONFLICT DO NOTHING;

-- 6. SERVICE_EXCEPTION: on weekday holidays, weekday service is removed (2)
--    and Sunday service is added (1)
INSERT INTO service_exception (feed_id, service_id, exception_date, exception_type)
SELECT f.feed_id, e.service_id, e.exception_date::date, e.exception_type
FROM (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f
CROSS JOIN (VALUES
    ('WKDY', '2026-12-25', 2), ('SUN', '2026-12-25', 1),
    ('WKDY', '2027-01-01', 2), ('SUN', '2027-01-01', 1),
    ('WKDY', '2027-05-31', 2), ('SUN', '2027-05-31', 1),
    ('WKDY', '2027-07-05', 2), ('SUN', '2027-07-05', 1),
    ('WKDY', '2027-09-06', 2), ('SUN', '2027-09-06', 1),
    ('WKDY', '2027-11-25', 2), ('SUN', '2027-11-25', 1)
) AS e(service_id, exception_date, exception_type)
ON CONFLICT DO NOTHING;

-- 7. TRIP: 8 trips per route (6 weekday, 1 Saturday, 1 Sunday)
--    trip_id looks like T07-3 = route R07, trip pattern 3
INSERT INTO trip (feed_id, trip_id, route_id, service_id, direction, headsign, wheelchair_accessible)
SELECT r.feed_id,
    'T' || substr(r.route_id, 2) || '-' || d.k,
    r.route_id,
    d.service_id,
    d.direction,
    CASE WHEN d.direction = 0
         THEN split_part(split_part(r.long_name, ' to ', 2), ' (', 1)
         ELSE 'Downtown' END,
    CASE WHEN (substr(r.route_id, 2)::int + d.k) % 9  = 0 THEN 2
         WHEN (substr(r.route_id, 2)::int + d.k) % 13 = 0 THEN 0
         ELSE 1 END
FROM route AS r
JOIN (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f ON f.feed_id = r.feed_id
CROSS JOIN (VALUES
    (1, 'WKDY', 0), (2, 'WKDY', 1), (3, 'WKDY', 0), (4, 'WKDY', 1),
    (5, 'WKDY', 0), (6, 'WKDY', 1), (7, 'SAT',  0), (8, 'SUN',  0)
) AS d(k, service_id, direction)
ON CONFLICT DO NOTHING;

-- 8. STOP_TIME: 8 stops per trip. Times are seconds after midnight.
--    Trip pattern 1..8 starts at 06:30, 07:00, 12:00, 12:30, 16:30, 17:00, 09:00, 10:00.
--    Direction 1 trips visit the same stops in reverse order.
WITH route_idx AS (
    SELECT r AS route_no,
           CASE WHEN r % 2 = 1 THEN (r - 1) / 2 ELSE r / 2 - 1 END AS k
    FROM generate_series(1, 60) AS r
),
pattern AS (
    SELECT ri.route_no, s.seq,
        CASE WHEN ri.route_no % 2 = 1
             -- odd routes: along one row of the grid
             THEN ((ri.k * 7) % 25) * 24 + (ri.k % 3) * 8 + s.seq
             -- even routes: along one column of the grid
             ELSE (((ri.k + ri.k / 24) % 3) * 8 + s.seq - 1) * 24 + (ri.k * 5) % 24 + 1
        END AS stop_no
    FROM route_idx AS ri
    CROSS JOIN generate_series(1, 8) AS s(seq)
),
trip_start (k, start_sec) AS (
    VALUES (1, 23400), (2, 25200), (3, 43200), (4, 45000),
           (5, 59400), (6, 61200), (7, 32400), (8, 36000)
),
timed AS (
    SELECT t.feed_id, t.trip_id, s.seq,
        'S' || lpad(p.stop_no::text, 3, '0') AS stop_id,
        ts.start_sec + (s.seq - 1) *
            CASE WHEN x.route_no >= 57 THEN 420 ELSE 150 + (x.route_no % 4) * 30 END AS arr
    FROM trip AS t
    JOIN (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f ON f.feed_id = t.feed_id
    CROSS JOIN LATERAL (
        SELECT substr(t.route_id, 2)::int AS route_no,
               split_part(t.trip_id, '-', 2)::int AS k
    ) AS x
    JOIN trip_start AS ts ON ts.k = x.k
    CROSS JOIN generate_series(1, 8) AS s(seq)
    JOIN pattern AS p
        ON p.route_no = x.route_no
       AND p.seq = CASE WHEN t.direction = 0 THEN s.seq ELSE 9 - s.seq END
)
INSERT INTO stop_time (feed_id, trip_id, stop_sequence, stop_id,
                       arrival_time, departure_time, pickup_type, drop_off_type)
SELECT feed_id, trip_id, seq, stop_id, arr,
       CASE WHEN seq = 8 THEN arr ELSE arr + 20 END,   -- 20 s dwell, none at the last stop
       CASE WHEN seq = 8 THEN 1 ELSE 0 END,            -- no pickup at the last stop
       CASE WHEN seq = 1 THEN 1 ELSE 0 END             -- no drop-off at the first stop
FROM timed
ON CONFLICT DO NOTHING;

-- 9. TRANSFER: walking links between neighbouring stops (all within 400 m),
--    stored in both directions. Distance is computed from the stop coordinates.
WITH pairs AS (
    SELECT g AS a_no, g + 1 AS b_no FROM generate_series(1, 599) AS g
    WHERE g % 24 <> 0 AND g % 3 = 0
    UNION ALL
    SELECT g, g + 24 FROM generate_series(1, 576) AS g
    WHERE g % 5 = 0
),
both_ways AS (
    SELECT a_no, b_no FROM pairs
    UNION ALL
    SELECT b_no, a_no FROM pairs
)
INSERT INTO transfer (from_feed_id, from_stop_id, to_feed_id, to_stop_id, distance_m, walk_minutes)
SELECT a.feed_id, a.stop_id, b.feed_id, b.stop_id, d.dist,
       GREATEST(1, ceil(d.dist / 80.0))::int
FROM both_ways AS w
JOIN (SELECT feed_id FROM feed WHERE version = 'demo-1') AS f ON TRUE
JOIN stop AS a ON a.feed_id = f.feed_id AND a.stop_id = 'S' || lpad(w.a_no::text, 3, '0')
JOIN stop AS b ON b.feed_id = f.feed_id AND b.stop_id = 'S' || lpad(w.b_no::text, 3, '0')
CROSS JOIN LATERAL (
    SELECT round(sqrt(power((b.latitude  - a.latitude)  * 111320, 2) +
                      power((b.longitude - a.longitude) * 75200,  2)))::int AS dist
) AS d
ON CONFLICT DO NOTHING;

COMMIT;

-- Verification: expected counts after a first run
--   feed 1, agency 3, route 60, stop 600, service 3, service_exception 12,
--   trip 480, stop_time 3840, transfer 580
SELECT 'feed' AS table_name, COUNT(*) AS row_count FROM feed
UNION ALL SELECT 'agency', COUNT(*) FROM agency
UNION ALL SELECT 'route', COUNT(*) FROM route
UNION ALL SELECT 'stop', COUNT(*) FROM stop
UNION ALL SELECT 'service', COUNT(*) FROM service
UNION ALL SELECT 'service_exception', COUNT(*) FROM service_exception
UNION ALL SELECT 'trip', COUNT(*) FROM trip
UNION ALL SELECT 'stop_time', COUNT(*) FROM stop_time
UNION ALL SELECT 'transfer', COUNT(*) FROM transfer
ORDER BY table_name;
