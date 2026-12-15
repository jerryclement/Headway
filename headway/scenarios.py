"""The eleven scenarios: five rider screens and six planner screens.

IDs and order follow the project proposal. Each entry names the Flask
endpoint that serves it and the statements in queries.sql it runs, so the
menus, the line maps and the "SQL behind this screen" panel all read from
one list.
"""
from __future__ import annotations

SCENARIOS = [
    dict(id="R1", group="rider", endpoint="rider_departures", icon="clock",
         title="Next departures", short="Departures",
         summary="The next three departures from each stop you saved.",
         sql=["r1_next_departures"]),
    dict(id="R2", group="rider", endpoint="rider_commute", icon="route",
         title="Commute check", short="Commute",
         summary="Trips that reach your origin, then your destination, inside your time window.",
         sql=["r2_commute_trips"]),
    dict(id="R3", group="rider", endpoint="rider_transfers", icon="walk",
         title="Transfers nearby", short="Transfers",
         summary="Stops within a short walk that are served by an agency your stop doesn't have.",
         sql=["r3_cross_agency_transfers"]),
    dict(id="R4", group="rider", endpoint="rider_alerts", icon="bell",
         title="Service alerts", short="Alerts",
         summary="Active notices on your saved stops, or on any route that serves one.",
         sql=["r4_my_active_alerts"]),
    dict(id="R5", group="rider", endpoint="rider_delays", icon="flag",
         title="Delay reports", short="Delays",
         summary="Report a late trip, then see its route's delays month by month.",
         sql=["create_delay_report", "r5_monthly_route_delays"]),
    dict(id="P1", group="planner", endpoint="planner_hubs", icon="swap",
         title="Transfer hubs", short="Hubs",
         summary="Stops ranked by the routes and agencies a rider can reach there or after a short walk.",
         sql=["p1_transfer_hubs"]),
    dict(id="P2", group="planner", endpoint="planner_frequency", icon="grid",
         title="Trips per hour", short="Frequency",
         summary="Trips starting in each hour on each route.",
         sql=["p2_trips_per_hour"]),
    dict(id="P3", group="planner", endpoint="planner_span", icon="span",
         title="Service span", short="Span",
         summary="First and last trip on each route for weekdays, Saturdays and Sundays.",
         sql=["p3_service_span"]),
    dict(id="P4", group="planner", endpoint="planner_gaps", icon="calendar",
         title="Weekend gaps", short="Gaps",
         summary="Stops with weekday service and none on weekends, by agency.",
         sql=["p4_weekday_only_stops"]),
    dict(id="P5", group="planner", endpoint="planner_reliability", icon="gauge",
         title="Peak delays", short="Reliability",
         summary="Routes ranked by average reported delay on trips that start in a peak window.",
         sql=["p5_peak_delay_ranking"]),
    dict(id="P6", group="planner", endpoint="planner_changes", icon="branch",
         title="Service change", short="Change",
         summary="Trips per route in two versions of a schedule.",
         sql=["p6_compare_feeds"]),
]

BY_ID = {s["id"]: s for s in SCENARIOS}
BY_ENDPOINT = {s["endpoint"]: s for s in SCENARIOS}
GROUPS = {
    "rider": [s for s in SCENARIOS if s["group"] == "rider"],
    "planner": [s for s in SCENARIOS if s["group"] == "planner"],
}

# statement name -> the scenario that runs it, for the list on the data page
USED_BY = {name: s["id"] for s in SCENARIOS for name in s["sql"]}

# The result columns each page reads by name. queries.sql can change in any other
# way without touching the app. If one of these goes missing after an edit there,
# ask() in app.py reports it on the screen instead of the page failing to build.
COLUMNS = {
    "list_feeds": ["feed_id", "publisher", "version", "valid_start_date", "valid_end_date"],
    "route_count_by_agency": ["agency", "version", "routes"],
    "users_by_role": ["role", "accounts"],
    "find_user_by_email": ["user_id", "email", "display_name", "role"],
    "my_saved_stops": ["feed_id", "stop_id", "nickname", "name"],
    "my_commutes": ["commute_id", "label", "from_stop", "to_stop", "earliest_departure", "latest_departure"],
    "search_stops": ["feed_id", "stop_id", "stop_code", "name"],
    "routes_by_agency": ["agency", "route_id", "short_name", "long_name"],
    "trip_timetable": ["name", "arrives", "departs"],
    "my_delay_reports": ["route", "trip_id", "reported_at", "delay_minutes", "crowding_level", "comment"],
    "r1_next_departures": ["stop_label", "route", "headsign", "departs"],
    "r2_commute_trips": ["route", "trip_id", "headsign", "departs", "arrives"],
    "r3_cross_agency_transfers": ["nearby_stop", "distance_m", "walk_minutes", "agency", "route_count", "routes"],
    "r4_my_active_alerts": ["severity", "headline", "message", "ends_at", "affects"],
    "r5_monthly_route_delays": ["month", "agency", "reports", "avg_delay", "max_delay"],
    "p1_transfer_hubs": ["stop_id", "name", "routes", "agencies"],
    "p2_trips_per_hour": ["agency", "route", "service_hour", "trips"],
    "p3_service_span": ["route", "day_type", "first_trip", "last_trip"],
    "p4_weekday_only_stops": ["agency", "weekday_only_stops"],
    "p5_peak_delay_ranking": ["publisher", "route", "reports", "avg_delay"],
    "p6_compare_feeds": ["route", "agency", "old_trips", "new_trips", "change"],
}

# The other statements in queries.sql that the pages run, for pickers and lists.
LOOKUPS = {
    "list_feeds": "Home, Data, R5, P2 to P6",
    "route_count_by_agency": "Home, Data",
    "users_by_role": "Data",
    "find_user_by_email": "Sign-in",
    "my_saved_stops": "R1, R3",
    "my_commutes": "R2",
    "search_stops": "R3",
    "routes_by_agency": "R5, P2",
    "trip_timetable": "R5",
    "my_delay_reports": "R5",
}
