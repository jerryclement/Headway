"""Headway web app: rider and planner screens over the team's database.

Every scenario screen runs a named statement from queries.sql, as written,
and shows that statement under its results. Run it locally with:

    flask --app app run --debug

Vercel finds the Flask instance named `app` in this file and serves the files
in public/ from its CDN, so there is nothing else to configure there.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import secrets
from functools import wraps
from pathlib import Path

try:  # .env.local is what `vercel env pull` writes and what db.py reads
    from dotenv import load_dotenv
    for _name in (".env.local", ".env"):
        load_dotenv(Path(__file__).with_name(_name))
except ImportError:
    pass

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

from headway import config, fmt, highlight, scenarios, shape, sqlfile
from headway.clock import Clock, parse_local
from headway.sources import Database, NotRecorded, QueryError, open_recorded

# The files in public/static/ are served by Vercel's CDN in production and by
# Flask on a laptop, at the same /static/ address in both places.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")


def _secret_key() -> str:
    """Sign session cookies with SECRET_KEY, or with something stable if it's unset.

    A random key would differ between Vercel instances and sign everyone out
    at random, so the fallbacks are values every instance shares. The last
    one, this file's own path, is for a laptop running the saved data, where
    there is nothing to protect and a restart shouldn't sign you out.
    """
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    shared = (config.database_url() or os.environ.get("VERCEL_DEPLOYMENT_ID") or os.environ.get("VERCEL_URL")
              or str(Path(__file__).resolve()))
    return hashlib.sha256(("headway-session:" + shared).encode()).hexdigest()


app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=config.on_vercel(),
    PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12),
    HEADWAY_CSRF=True,           # tools/snapshot.py and the tests turn this off
    HEADWAY_SOURCE_FACTORY=None,  # ... and swap in their own data source
    HEADWAY_CLOCK=None,           # ... and fix the clock
)
app.jinja_env.filters.update(fmt.FILTERS)
app.jinja_env.filters["sql"] = highlight.sql
app.jinja_env.globals["plural"] = fmt.plural
app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True


# --------------------------------------------------------------------------
# Data source, clock and the one function every screen uses to get rows
# --------------------------------------------------------------------------
class Unavailable:
    """Stands in for a data source that isn't set up, and says what to do."""

    def __init__(self, kind: str, headline: str, message: str):
        self.kind, self.headline, self.message, self.meta = kind, headline, message, {}

    def run(self, name, params):
        raise QueryError(name, self.message, headline=self.headline)

    def close(self):
        pass


def source():
    if "source" not in g:
        factory = app.config["HEADWAY_SOURCE_FACTORY"]
        mode = config.data_mode()
        if factory:
            g.source = factory()
        elif mode == "db":
            url = config.database_url()
            g.source = Database(url) if url else Unavailable(
                "db", "No database is set.", "HEADWAY_DATA is db, but POSTGRES_URL is empty.")
        elif config.recording_path(mode).exists():
            g.source = open_recorded(mode)
        else:
            g.source = Unavailable(mode, "No snapshot has been saved yet.",
                                   "Run python tools/snapshot.py, or set HEADWAY_DATA to sample.")
    return g.source


@app.teardown_appcontext
def close_source(_exc):
    src = g.pop("source", None)
    if src is not None:
        src.close()


def clock() -> Clock:
    if "clock" not in g:
        src = source()
        if src.kind != "db" and src.meta.get("as_of"):
            g.clock = Clock(parse_local(src.meta["as_of"]), "recording")
        elif app.config["HEADWAY_CLOCK"]:
            g.clock = Clock(app.config["HEADWAY_CLOCK"], "tool")
        elif parse_local(session.get("clock")):
            g.clock = Clock(parse_local(session["clock"]), "session")
        elif parse_local(os.environ.get("HEADWAY_NOW")):
            g.clock = Clock(parse_local(os.environ["HEADWAY_NOW"]), "environment")
        else:
            g.clock = Clock()
    return g.clock


class Result:
    """What a statement gave back: rows, or the reason there are none."""

    def __init__(self, name, rows=None, ms=None, error=None, missing=False, headline=None, params=None):
        self.name, self.rows, self.ms = name, rows or [], ms
        self.error, self.missing = error, missing
        self.headline = headline    # set when the SQL never ran: no database, or no connection to it
        self.params = params or {}  # the values that went in for :name

    @property
    def reason(self) -> str:
        """The failure in a sentence or two, for a flash message."""
        if self.headline:
            return f"{self.headline} {self.error}"
        return "PostgreSQL said: " + self.error

    @property
    def ok(self) -> bool:
        return self.error is None and not self.missing

    @property
    def first(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)

    def __len__(self):
        return len(self.rows)

    def __bool__(self):
        # A result with no rows, or a failed one, is still a result. Templates
        # test "{% if trips %}" to ask whether the statement was run at all.
        return True


def ask(name: str, **params) -> Result:
    """Run one named statement. A failure comes back as a Result the page can show.

    A screen can pass more values than the statement uses. Only the ones the
    statement names as :name are sent. The pages read result columns by name,
    so a column that has gone missing is reported here, where the screen can
    show it, instead of breaking the page further on.
    """
    try:
        if not name.startswith("count:"):
            params = {key: params[key] for key in sqlfile.load(name).params if key in params}
        rows, ms = source().run(name, params)
        absent = [column for column in scenarios.COLUMNS.get(name, ()) if rows and column not in rows[0]]
        if absent:
            listed = ", ".join(absent)
            result = Result(name, params=params, headline="A column this page reads is missing.",
                            error=f"{name} doesn't return {listed}. The page reads "
                                  f"{'it' if len(absent) == 1 else 'them'} by name, so rename "
                                  f"{'it' if len(absent) == 1 else 'them'} back in queries.sql or change the page to match.")
        else:
            result = Result(name, rows, ms, params=params)
    except LookupError as exc:
        result = Result(name, error=str(exc), headline="The statement wasn't found.")
    except QueryError as exc:
        app.logger.warning("statement %s failed: %s", name, exc.detail)
        result = Result(name, error=exc.message, headline=exc.headline, params=params)
    except NotRecorded:
        result = Result(name, missing=True, params=params)
    g.setdefault("asked", {})[name] = result
    return result


# --------------------------------------------------------------------------
# Accounts
# --------------------------------------------------------------------------
def me():
    return session.get("user")


def can(group: str, user=None) -> bool:
    """Riders (role 'user') get the rider menu, planners the planner menu, admins both."""
    user = user or me()
    if not user:
        return False
    return user["role"] in (("user", "admin") if group == "rider" else ("planner", "admin"))


def home_for(user) -> str:
    return url_for("planner_menu" if user["role"] == "planner" else "rider_menu")


def safe_next(target: str | None) -> str | None:
    """Only follow a ?next= that stays on this site."""
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return None


def needs(group: str):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not me():
                return redirect(url_for("sign_in", next=request.full_path.rstrip("?"), **{"as": group}))
            if not can(group):
                return render_template("wrong_role.html", group=group), 403
            return view(*args, **kwargs)
        return wrapped
    return decorator


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(16)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST" and app.config["HEADWAY_CSRF"]:
        sent = request.form.get("csrf", "").encode()
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "").encode()):
            abort(400)


@app.after_request
def security_headers(response):
    """The pages load only their own CSS, script, fonts and icons, so say so."""
    response.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


# --------------------------------------------------------------------------
# What every template can see
# --------------------------------------------------------------------------
_asset_versions: dict[str, str] = {}


def asset(filename: str) -> str:
    """A /static/ address with a short content hash, so a new deploy isn't served stale CSS."""
    if app.debug or filename not in _asset_versions:
        try:
            digest = hashlib.sha256((Path(app.static_folder) / filename).read_bytes()).hexdigest()[:8]
        except OSError:
            digest = "0"
        _asset_versions[filename] = digest
    return url_for("static", filename=filename, v=_asset_versions[filename])


def changed_since_saved() -> list[str]:
    """Statements whose text no longer matches the text the saved results were made from.

    A recording keeps a short hash of each statement it ran. When queries.sql
    is edited later, the saved rows are from the earlier SQL, and the pages
    say so instead of showing old rows under new SQL without comment.
    """
    if "stale" not in g:
        src, changed = source(), []
        if src.kind != "db":
            for name, saved in (src.meta.get("statements") or {}).items():
                try:
                    if sqlfile.load(name).mark != saved:
                        changed.append(name)
                except LookupError:
                    changed.append(name)
        g.stale = sorted(changed)
    return g.stale


def sql_panel():
    """The statements behind the current screen: the scenario's own, then the lookups it also ran."""
    scenario = scenarios.BY_ENDPOINT.get(request.endpoint)
    if not scenario:
        return None
    asked = g.get("asked", {})
    main = []
    for name in scenario["sql"]:
        try:
            main.append(dict(query=sqlfile.load(name), result=asked.get(name)))
        except LookupError:
            main.append(dict(query=None, name=name, result=asked.get(name)))
    also = []
    for name, result in asked.items():
        if name in scenario["sql"] or name.startswith("count:"):
            continue
        try:
            also.append(dict(query=sqlfile.load(name), result=result))
        except LookupError:
            pass
    return dict(main=main, also=also)


@app.context_processor
def shared():
    src = source()
    return dict(
        me=me(), can=can, clock=clock(), mode=src.kind, recording=src.meta if src.kind != "db" else None,
        groups=scenarios.GROUPS, scenario=scenarios.BY_ENDPOINT.get(request.endpoint),
        csrf_token=csrf_token, asset=asset, sql_panel=sql_panel, stale=changed_since_saved(),
        require_password=config.require_password(),
    )


# --------------------------------------------------------------------------
# Small helpers the screens share
# --------------------------------------------------------------------------
def pick(rows, chosen):
    """The row the query string asks for, or the first one."""
    for row in rows:
        if chosen(row):
            return row
    return rows[0] if rows else None


def date_arg(name: str, default: dt.date) -> dt.date:
    """A date from the query string, written 2026-12-15, or the default."""
    try:
        return dt.date.fromisoformat(request.args.get(name, ""))
    except ValueError:
        return default


def int_arg(name: str, default: int, low: int, high: int) -> int:
    value = request.args.get(name, type=int)
    return default if value is None else max(low, min(high, value))


def time_arg(name: str, default: str) -> str:
    """A time of day from the query string, written 06:00, or the default."""
    value = request.args.get(name, "")
    return value if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value) else default


def chosen_feed(feeds: Result, name: str = "feed"):
    """The feed the query string names, or the one in effect today."""
    wanted = request.values.get(name, type=int)
    return (next((f for f in feeds if f["feed_id"] == wanted), None)
            or shape.current_feed(feeds.rows, clock().today.isoformat()))


# --------------------------------------------------------------------------
# Home, sign-in, menus
# --------------------------------------------------------------------------
@app.route("/")
def home():
    feeds = ask("list_feeds")
    agencies = ask("route_count_by_agency")
    counts = {table: ask(f"count:{table}") for table in ("route", "stop", "trip", "stop_time")}
    return render_template("home.html", feeds=feeds, agencies=agencies, counts=counts,
                           coverage=shape.coverage(feeds.rows, clock().today.isoformat()))


@app.route("/sign-in", methods=["GET", "POST"])
def sign_in():
    target = safe_next(request.values.get("next"))
    if request.method == "POST":
        found, user = None, None
        email = (request.form.get("email") or "").strip()
        if email:
            found = ask("find_user_by_email", email=email)
            user = found.first
            if user and config.require_password():
                from werkzeug.security import check_password_hash
                try:
                    matches = check_password_hash(user.get("password_hash") or "", request.form.get("password", ""))
                except ValueError:
                    matches = False
                user = user if matches else None
        if user:
            keep_clock = session.get("clock")
            session.clear()
            if keep_clock:
                session["clock"] = keep_clock
            session.permanent = True
            session["user"] = dict(id=user["user_id"], email=user["email"], role=user["role"],
                                   name=user["display_name"] or user["email"])
            return redirect(target or home_for(session["user"]))
        if found is not None and found.error:
            flash("Sign-in couldn't read the account table. " + found.reason, "error")
        elif found is not None and found.missing:
            flash("That account isn't in the saved data. Pick one of the accounts listed here.", "error")
        elif config.require_password():
            flash("That email and password don't match an account.", "error")
        else:
            flash("No account uses that email.", "error")
    accounts = ask("demo_accounts", per_role=config.DEMO_ACCOUNTS_PER_ROLE)
    return render_template("sign_in.html", accounts=accounts, target=target, want=request.args.get("as"))


@app.post("/sign-out")
def sign_out():
    session.clear()
    return redirect(url_for("home"))


@app.route("/rider")
@needs("rider")
def rider_menu():
    return render_template("menu.html", group="rider")


@app.route("/planner")
@needs("planner")
def planner_menu():
    return render_template("menu.html", group="planner")


# --------------------------------------------------------------------------
# Rider screens, R1 to R5
# --------------------------------------------------------------------------
@app.route("/rider/departures")
@needs("rider")
def rider_departures():
    now = clock()
    saved = ask("my_saved_stops", user_id=me()["id"])
    found = ask("r1_next_departures", travel_date=now.today, user_id=me()["id"], after_time=now.time_text)
    return render_template("rider/departures.html", saved=saved, found=found,
                           cards=shape.departure_cards(saved.rows, found.rows, now.now_s))


@app.route("/rider/commute")
@needs("rider")
def rider_commute():
    now = clock()
    commutes = ask("my_commutes", user_id=me()["id"])
    wanted = request.args.get("commute", type=int)
    chosen = pick(commutes.rows, lambda c: c["commute_id"] == wanted)
    found = None
    if chosen:
        found = ask("r2_commute_trips", commute_id=chosen["commute_id"], user_id=me()["id"], travel_date=now.today)
        shape.commute_trips(found.rows, now.now_s)
    return render_template("rider/commute.html", commutes=commutes, chosen=chosen, found=found)


@app.route("/rider/transfers")
@needs("rider")
def rider_transfers():
    saved = ask("my_saved_stops", user_id=me()["id"])
    feed, stop = request.args.get("feed", type=int), request.args.get("stop")
    search = " ".join((request.args.get("q") or "").split())[:60]
    matches = ask("search_stops", travel_date=clock().today, search_text=search) if search else None

    tabs = sorted(saved.rows, key=lambda s: fmt.natural_key(s["nickname"] or s["name"]))

    def transfers_from(place):
        return ask("r3_cross_agency_transfers", feed_id=place["feed_id"], stop_id=place["stop_id"])

    chosen = found = looked_up = None
    if feed is not None and stop:
        chosen = next((s for s in tabs if s["feed_id"] == feed and s["stop_id"] == stop), None)
        if not chosen:  # a stop reached through the search box
            looked_up = ask("stop_details", feed_id=feed, stop_id=stop)
            chosen = looked_up.first
        found = transfers_from(chosen) if chosen else None
    elif not search and tabs:
        # No stop asked for: open on the first saved stop that has a transfer to show,
        # or on the first one whose query failed, so the failure isn't hidden behind a tab.
        for place in tabs:
            result = transfers_from(place)
            if chosen is None or result.rows or not result.ok:
                chosen, found = place, result
            if result.rows or not result.ok:
                break
        g.asked["r3_cross_agency_transfers"] = found  # the SQL panel describes the stop on screen
    return render_template("rider/transfers.html", saved=saved, tabs=tabs, chosen=chosen, found=found,
                           search=search, matches=matches, looked_up=looked_up)


@app.route("/rider/alerts")
@needs("rider")
def rider_alerts():
    found = ask("r4_my_active_alerts", user_id=me()["id"])
    return render_template("rider/alerts.html", found=found, alerts=shape.alerts(found.rows))


CROWDING = {1: "Seats free", 2: "Few seats", 3: "Standing room", 4: "Crowded", 5: "Full"}


@app.route("/rider/delays", methods=["GET", "POST"])
@needs("rider")
def rider_delays():
    now, user = clock(), me()
    feeds = ask("list_feeds")
    feed = chosen_feed(feeds)
    route_id, trip_id = request.values.get("route") or None, request.values.get("trip") or None

    routes = trip = timetable = trips = history = None
    if feed and trip_id:
        # A link from R2 or from "Your reports" names the trip and not its feed, so the
        # lookup covers every loaded version. The same trip ID can be in two versions of
        # a schedule. The feed already chosen wins, and otherwise the screen moves to the
        # feed the trip is in.
        trip = ask("trip_route", trip_id=trip_id)
        if trip.ok and not trip.rows:
            abort(404)
        if trip.rows:
            row = next((r for r in trip.rows if r["feed_id"] == feed["feed_id"]), trip.rows[0])
            trip.rows = [row]
            feed = next((f for f in feeds if f["feed_id"] == row["feed_id"]), feed)
            route_id = row["route_id"]
    feed_id = feed["feed_id"] if feed else None
    if feed_id is not None:
        routes = ask("routes_by_agency", feed_id=feed_id)
        if trip_id:
            timetable = ask("trip_timetable", feed_id=feed_id, trip_id=trip_id)
        if route_id:
            trips = ask("route_trips", feed_id=feed_id, route_id=route_id, travel_date=now.today)

    errors, form = {}, {}
    if request.method == "POST":
        if not (trip and trip.first):
            abort(400)
        form = dict(delay=request.form.get("delay", "").strip(), crowding=request.form.get("crowding", ""),
                    comment=request.form.get("comment", "").strip())
        delay = int(form["delay"]) if form["delay"].isdecimal() and len(form["delay"]) <= 3 else None
        if delay is None or delay > 240:
            errors["delay"] = "Enter the delay in whole minutes, from 0 to 240."
        crowding = int(form["crowding"]) if form["crowding"] in ("1", "2", "3", "4", "5") else None
        if len(form["comment"]) > 280:
            errors["comment"] = "Keep the comment to 280 characters."
        if not errors:
            if source().kind == "db":
                saved = ask("create_delay_report", user_id=user["id"], feed_id=feed_id, trip_id=trip_id,
                            delay_minutes=delay, crowding_level=crowding, comment=form["comment"] or None)
                if saved.ok:
                    flash("Report sent.", "ok")
                else:
                    flash("The report wasn't saved. " + saved.reason, "error")
            else:
                flash("The report wasn't saved, because the app is showing saved data. "
                      "On the live database this form runs create_delay_report.", "error")
            return redirect(url_for("rider_delays", feed=feed_id, trip=trip_id))

    if feed_id is not None and route_id:
        history = ask("r5_monthly_route_delays", route_id=route_id, feed_id=feed_id)
        shape.bars(history.rows, "avg_delay")
    mine = ask("my_delay_reports", user_id=user["id"])
    picked = next((r for r in routes if r["route_id"] == route_id), None) if routes and route_id else None
    trip_list = trips.rows if trips else []
    if "all" not in request.args:
        trip_list = shape.trips_near(trip_list, now.now_s, keep=trip_id)
    return render_template("rider/delays.html", feeds=feeds, feed=feed, routes=routes, picked=picked,
                           route_id=route_id, trips=trips, trip_list=trip_list, trip=trip, trip_id=trip_id,
                           timetable=timetable,
                           history=history, mine=mine, errors=errors, form=form,
                           crowding=CROWDING), (400 if errors else 200)


# --------------------------------------------------------------------------
# Planner screens, P1 to P6
# --------------------------------------------------------------------------
@app.route("/planner/hubs")
@needs("planner")
def planner_hubs():
    min_routes = int_arg("min", config.P1_MIN_ROUTES, 1, 50)
    max_rows = int_arg("rows", config.P1_MAX_ROWS, 5, 100)
    found = ask("p1_transfer_hubs", travel_date=clock().today, min_routes=min_routes, max_rows=max_rows)
    shape.bars(found.rows, "routes")
    return render_template("planner/hubs.html", found=found, min_routes=min_routes, max_rows=max_rows)


@app.route("/planner/frequency")
@needs("planner")
def planner_frequency():
    day = date_arg("date", clock().today)
    feeds = ask("list_feeds")
    feed = shape.current_feed(feeds.rows, day.isoformat())
    routes = ask("routes_by_agency", feed_id=feed["feed_id"]) if feed else None
    wanted = request.args.get("route") or None
    picked = next((r for r in routes if r["route_id"] == wanted), None) if routes and wanted else None
    found = ask("p2_trips_per_hour", travel_date=day, route_id=picked["route_id"] if picked else None)
    return render_template("planner/frequency.html", found=found, grid=shape.frequency_grid(found.rows),
                           steps=shape.HEAT_STEPS, day=day, routes=routes, picked=picked)


@app.route("/planner/span")
@needs("planner")
def planner_span():
    feeds = ask("list_feeds")
    feed = chosen_feed(feeds)
    found = ask("p3_service_span", feed_id=feed["feed_id"]) if feed else None
    return render_template("planner/span.html", feeds=feeds, feed=feed, found=found,
                           chart=shape.span_chart(found.rows) if found else None)


@app.route("/planner/weekend-gaps")
@needs("planner")
def planner_gaps():
    feeds = ask("list_feeds")
    feed = chosen_feed(feeds)
    found = ask("p4_weekday_only_stops", feed_id=feed["feed_id"]) if feed else None
    if found:
        shape.bars(found.rows, "weekday_only_stops")
    return render_template("planner/gaps.html", feeds=feeds, feed=feed, found=found,
                           total=sum(r["weekday_only_stops"] or 0 for r in found) if found else 0)


@app.route("/planner/reliability")
@needs("planner")
def planner_reliability():
    windows = config.P5_WINDOWS
    start, end = time_arg("from", windows[0][1]), time_arg("to", windows[0][2])
    min_reports = int_arg("min", config.P5_MIN_REPORTS, 1, 1000)
    found = ask("p5_peak_delay_ranking", peak_start=start, peak_end=end, min_reports=min_reports)
    shape.bars(found.rows, "avg_delay")
    return render_template("planner/reliability.html", found=found, windows=windows, start=start, end=end,
                           min_reports=min_reports)


def same_weekday_on_or_after(day: dt.date, earliest: dt.date) -> dt.date:
    """The first date on or after `earliest` that falls on the same weekday as `day`."""
    return earliest + dt.timedelta(days=(day.weekday() - earliest.weekday()) % 7)


@app.route("/planner/service-change")
@needs("planner")
def planner_changes():
    today = clock().today
    feeds = ask("list_feeds")
    by_id = {f["feed_id"]: f for f in feeds}
    old = by_id.get(request.args.get("old", type=int)) or shape.current_feed(feeds.rows, today.isoformat())
    new = by_id.get(request.args.get("new", type=int))
    if old and not new:
        # default: the same publisher's version that starts latest, if there is another one
        others = [f for f in feeds if f["feed_id"] != old["feed_id"] and f["publisher"] == old["publisher"]]
        others.sort(key=lambda f: f["valid_start_date"] or "")
        new = others[-1] if others else old

    found = change = old_date = new_date = None
    one_version = bool(old and new and old["feed_id"] == new["feed_id"])
    if old and new:
        old_date = date_arg("old_date", today)
        if one_version:
            new_date = old_date  # the statement tells its two sides apart by feed, so one feed means one date
        else:
            starts = dt.date.fromisoformat(new["valid_start_date"]) if new["valid_start_date"] else today
            new_date = date_arg("new_date", same_weekday_on_or_after(old_date, max(today, starts)))
        found = ask("p6_compare_feeds", old_feed_id=old["feed_id"], old_date=old_date,
                    new_feed_id=new["feed_id"], new_date=new_date)
        change = shape.change_rows(found.rows)
    return render_template("planner/changes.html", feeds=feeds, old=old, new=new, old_date=old_date,
                           new_date=new_date, one_version=one_version, found=found, change=change)


# --------------------------------------------------------------------------
# Data page, the clock, and the connection check
# --------------------------------------------------------------------------
@app.route("/data")
def data_page():
    feeds = ask("list_feeds")
    counts = {table: ask(f"count:{table}") for table in config.TABLES}
    total = sum(c.first["n"] for c in counts.values() if c.ok and c.first)
    statements = [dict(query=q, used_by=scenarios.USED_BY.get(q.name), lookup=scenarios.LOOKUPS.get(q.name))
                  for q in sqlfile.team()]
    # Which of the two helper functions the database lacks, and the screens whose
    # statement calls one of those. The list is read from the SQL, so it follows queries.sql.
    functions = ask("helper_functions")
    lacking = [name for name in ("services_on", "current_feeds") if functions.first and not functions.first.get(name)]
    blocked = []
    if lacking:
        calls = re.compile(r"\b(" + "|".join(lacking) + r")\s*\(")
        blocked = [s["id"] for s in scenarios.SCENARIOS
                   if any(calls.search(item["query"].text) for item in statements if item["query"].name in s["sql"])]
    return render_template("data.html", feeds=feeds, counts=counts, total=total,
                           agencies=ask("route_count_by_agency"), roles=ask("users_by_role"),
                           functions=functions, lacking=lacking, blocked=blocked, statements=statements,
                           schedule_tables=config.SCHEDULE_TABLES, rider_tables=config.RIDER_TABLES,
                           coverage=shape.coverage(feeds.rows, clock().today.isoformat()),
                           secret_set=bool(os.environ.get("SECRET_KEY")), on_vercel=config.on_vercel(),
                           env_clock=os.environ.get("HEADWAY_NOW"))


@app.post("/clock")
def set_clock():
    """Fix the clock for this browser, or let it run again. Only matters on the live database."""
    if "reset" in request.form:
        session.pop("clock", None)
        flash("The clock is running on the current time.", "ok")
    else:
        chosen = parse_local(request.form.get("at"))
        if chosen:
            session["clock"] = chosen.isoformat(timespec="minutes")
            flash("The clock is set to " + fmt.moment(chosen) + " for this browser.", "ok")
        else:
            flash("That date and time couldn't be read.", "error")
    return redirect(safe_next(request.form.get("next")) or url_for("data_page"))


@app.route("/test-db")
def test_db():
    """The connection check from the first version of this app, kept as it was.

    It opens its own connection through db.py, so it tests POSTGRES_URL in
    .env.local without going through the rest of the app.
    """
    try:
        from db import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT current_database();")
                result = cursor.fetchone()
    except KeyError:
        return "POSTGRES_URL isn't set, so there is no database to test.", 503
    except Exception as exc:  # any driver or network error: say so without printing the address
        app.logger.warning("test-db failed: %s", exc)
        return "Couldn't connect to the database. The server log has the reason.", 503
    return f"Successfully connected to: {result[0]}"


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------
@app.errorhandler(400)
def bad_request(_exc):
    return render_template("error.html", title="That form has expired",
                           text="Go back, reload the page and send it again."), 400


@app.errorhandler(404)
def not_found(_exc):
    return render_template("error.html", title="There's no page at this address",
                           text="It may have moved, or the link may be wrong."), 404


@app.errorhandler(500)
def server_error(_exc):
    return render_template("error.html", title="The page couldn't be built",
                           text="The server log has the details."), 500


if __name__ == "__main__":
    app.run(debug=True)
