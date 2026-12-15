"""Turns query rows into the shapes the pages draw.

The SQL in queries.sql does the joining, grouping and counting. What is left
here is layout work: grouping departures under their stop, pivoting
route-by-hour rows into a grid, placing span bars on a time axis, sizing bars.
"""
from __future__ import annotations

from .fmt import hhmm_seconds, natural_key

# P2 heat steps: trips per hour -> a step from 1 (lightest) to 6 (darkest)
HEAT_STEPS = [(1, "1"), (2, "2"), (4, "3 to 4"), (8, "5 to 8"), (12, "9 to 12"), (None, "13 or more")]

DAY_TYPES = ["Weekday", "Saturday", "Sunday"]

# severity in service_alert -> (icon, disc color, label)
ALERT_LOOKS = {"severe": ("severe", "coral", "Severe"), "warning": ("warning", "amber", "Warning"),
               "info": ("info", "sky", "Notice")}

# the change column of p6_compare_feeds -> (css state, label)
CHANGE_LABELS = {"added": ("new", "New route"), "removed": ("cut", "Cut"), "increased": ("more", "More trips"),
                 "reduced": ("fewer", "Fewer trips"), "unchanged": ("same", "No change")}


def heat_step(trips: int) -> int:
    if not trips:
        return 0
    for step, (top, _label) in enumerate(HEAT_STEPS, start=1):
        if top is None or trips <= top:
            return step
    return len(HEAT_STEPS)


def in_effect(feed: dict, today: str) -> bool:
    """True when a feed's valid dates include today. Dates are ISO strings."""
    return ((not feed.get("valid_start_date") or feed["valid_start_date"] <= today)
            and (not feed.get("valid_end_date") or feed["valid_end_date"] >= today))


def current_feed(feeds: list[dict], today: str) -> dict | None:
    """The feed to use when a screen needs one: the first in effect today, else the first listed.

    list_feeds returns each publisher's feeds newest load first, the same
    order current_feeds() in queries.sql uses to pick one.
    """
    return next((f for f in feeds if in_effect(f, today)), feeds[0] if feeds else None)


def coverage(feeds: list[dict], today: str) -> list[dict]:
    """For each publisher: the feed in effect today, and the nearest ones before and after."""
    by_publisher: dict[str, list[dict]] = {}
    for feed in feeds:
        by_publisher.setdefault(feed["publisher"] or "No publisher", []).append(feed)
    out = []
    for publisher, items in by_publisher.items():
        later = sorted((f for f in items if f.get("valid_start_date") and f["valid_start_date"] > today),
                       key=lambda f: f["valid_start_date"])
        earlier = sorted((f for f in items if f.get("valid_end_date") and f["valid_end_date"] < today),
                         key=lambda f: f["valid_end_date"], reverse=True)
        out.append(dict(publisher=publisher, current=next((f for f in items if in_effect(f, today)), None),
                        later=later[0] if later else None, earlier=earlier[0] if earlier else None, feeds=items))
    return out


def bars(rows: list[dict], key: str) -> list[dict]:
    """Give each row a 'bar' from 0 to 100: its value as a share of the largest one."""
    top = max((float(r[key] or 0) for r in rows), default=0) or 1
    for row in rows:
        row["bar"] = round(float(row[key] or 0) / top * 100, 1)
    return rows


def departure_cards(saved: list[dict], rows: list[dict], now_s: int) -> list[dict]:
    """R1: one card per stop the query returned, then the saved stops with nothing left today.

    The query labels a stop with its nickname, or its name when it has none.
    The same label finds the stop's own name in the saved-stop list.
    """
    by_label = {(s["nickname"] or s["name"]): s for s in reversed(saved)}
    cards: dict[str, dict] = {}
    for row in rows:
        label = row["stop_label"]
        card = cards.setdefault(label, dict(label=label, stop=by_label.get(label), departures=[]))
        seconds = hhmm_seconds(row["departs"])
        card["departures"].append(dict(route=row["route"], headsign=row["headsign"], departs=row["departs"],
                                       wait_s=None if seconds is None else seconds - now_s))
    for label in sorted(set(by_label) - set(cards)):
        cards[label] = dict(label=label, stop=by_label[label], departures=[])
    return list(cards.values())


def commute_trips(rows: list[dict], now_s: int) -> list[dict]:
    """R2: mark each trip as left, next or later against the clock, and work out the ride time."""
    next_found = False
    for row in rows:
        leaves, arrives = hhmm_seconds(row["departs"]), hhmm_seconds(row["arrives"])
        row["ride_min"] = None if leaves is None or arrives is None else max(0, (arrives - leaves) // 60)
        if leaves is not None and leaves < now_s:
            row["status"] = "left"
        elif leaves is not None and not next_found:
            row["status"], row["wait_s"], next_found = "next", leaves - now_s, True
        else:
            row["status"] = "later"
    return rows


TRIP_PILLS = 24


def trips_near(rows: list[dict], now_s: int, keep: str | None = None) -> list[dict]:
    """R5: at most TRIP_PILLS of a route's trips, starting with the ones that leave about now.

    A frequent route has hundreds of trips a day, too many to list as buttons.
    The trip already picked stays in the list wherever it falls.
    """
    if len(rows) <= TRIP_PILLS:
        return rows
    starts = [hhmm_seconds(t["starts"]) or 0 for t in rows]
    first = next((i for i, start in enumerate(starts) if start >= now_s - 1800), len(rows))
    first = max(0, min(first, len(rows) - TRIP_PILLS))
    picked = set(range(first, first + TRIP_PILLS))
    picked.update(i for i, t in enumerate(rows) if keep and t["trip_id"] == keep)
    return [rows[i] for i in sorted(picked)]


def alerts(rows: list[dict]) -> list[dict]:
    """R4: pick each alert's look and split the 'affects' list into stops and routes."""
    out = []
    for row in rows:
        kind = (row["severity"] or "info").lower()
        kind = kind if kind in ALERT_LOOKS else "info"
        icon, tone, label = ALERT_LOOKS[kind]
        parts = [p.strip() for p in (row["affects"] or "").split(", ") if p.strip()]
        out.append(dict(row, kind=kind, icon=icon, tone=tone, label=label,
                        stops=[p[5:] for p in parts if p.startswith("Stop ")],
                        routes=sorted((p[6:] for p in parts if p.startswith("Route ")), key=natural_key),
                        other=[p for p in parts if not p.startswith(("Stop ", "Route "))]))
    return out


def frequency_grid(rows: list[dict]) -> dict | None:
    """P2: pivot (agency, route, hour, trips) rows into one line per route and one column per hour."""
    routes: dict[tuple, dict] = {}
    for row in rows:
        item = routes.setdefault((row["agency"], row["route"]),
                                 dict(agency=row["agency"], route=row["route"], by_hour={}, total=0))
        hour = int(row["service_hour"])
        item["by_hour"][hour] = item["by_hour"].get(hour, 0) + row["trips"]
        item["total"] += row["trips"]
    if not routes:
        return None
    first = min(h for item in routes.values() for h in item["by_hour"])
    last = max(h for item in routes.values() for h in item["by_hour"])
    hours = list(range(first, last + 1))
    ordered = sorted(routes.values(), key=lambda item: (item["agency"], natural_key(item["route"])))
    agencies: dict[str, list[dict]] = {}
    for item in ordered:
        item["cells"] = [dict(hour=h, trips=item["by_hour"].get(h, 0), step=heat_step(item["by_hour"].get(h, 0)))
                         for h in hours]
        item["peak"] = max(item["by_hour"].values())
        agencies.setdefault(item["agency"], []).append(item)
    top = max(ordered, key=lambda item: item["peak"])
    top_hour = max(top["by_hour"], key=lambda h: top["by_hour"][h])
    return dict(hours=hours, agencies=agencies, routes=len(ordered), trips=sum(i["total"] for i in ordered),
                busiest=dict(route=top["route"], hour=top_hour, trips=top["peak"]))


def span_chart(rows: list[dict]) -> dict | None:
    """P3: place each route's first-to-last trip on one shared time axis, a line per day type."""
    timed = []
    for row in rows:
        first, last = hhmm_seconds(row["first_trip"]), hhmm_seconds(row["last_trip"])
        if first is not None and last is not None:
            timed.append((row, first, last))
    if not timed:
        return None
    start_hour = min(first for _, first, _ in timed) // 3600
    end_hour = max(last for _, _, last in timed) // 3600 + 1
    total = (end_hour - start_hour) * 3600
    routes: dict[str, dict] = {}
    for row, first, last in timed:
        row["left"] = round((first - start_hour * 3600) / total * 100, 2)
        row["width"] = round((last - first) / total * 100, 2)
        row["one_trip"] = first == last
        routes.setdefault(row["route"], dict(route=row["route"], by_day={}))["by_day"][row["day_type"]] = row
    step = 2 if end_hour - start_hour <= 16 else 3
    ticks = [dict(hour=h, left=round((h - start_hour) / (end_hour - start_hour) * 100, 2))
             for h in range(start_hour, end_hour + 1) if h % step == 0]
    # one thin gridline per tick, drawn as the background of every track cell
    grid = ", ".join(f"linear-gradient(var(--grid), var(--grid)) {t['left']}% 0 / 1px 100% no-repeat"
                     for t in ticks)
    ordered = list(routes.values())  # the query's own order, by route ID
    for item in ordered:
        # always three lines per route, so a day with no service shows as a gap
        item["days"] = [dict(day_type=d, row=item["by_day"].get(d)) for d in DAY_TYPES]
    return dict(routes=ordered, ticks=ticks, grid=grid)


def change_rows(rows: list[dict]) -> dict:
    """P6: read each route's change label and size its bar against the largest change."""
    for row in rows:
        row["diff"] = (row["new_trips"] or 0) - (row["old_trips"] or 0)
    scale = max((abs(r["diff"]) for r in rows), default=0) or 1
    counts = {"new": 0, "cut": 0, "more": 0, "fewer": 0, "same": 0}
    for row in rows:
        row["status"], row["status_label"] = CHANGE_LABELS.get(row["change"], ("same", str(row["change"])))
        counts[row["status"]] += 1
        row["bar"] = round(abs(row["diff"]) / scale * 100, 1)
    return dict(rows=rows, counts=counts,
                old_total=sum(r["old_trips"] or 0 for r in rows),
                new_total=sum(r["new_trips"] or 0 for r in rows))
