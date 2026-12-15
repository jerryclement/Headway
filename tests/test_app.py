"""Every page opens for the right account, and the forms behave."""
from __future__ import annotations

import html
import re

import pytest
from flask import url_for

import app as web
from headway import fmt, scenarios, sqlfile
from headway.clock import parse_local
from headway.sources import UNREACHABLE, NotRecorded, QueryError, open_recorded

QUERY_FAILED = "callout--bad"
NOT_SAVED = "isn't in the saved data"


def address(endpoint: str) -> str:
    with web.app.test_request_context():
        return url_for(endpoint)


def text_of(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.mark.parametrize("path", ["/", "/data", "/sign-in"])
def test_public_pages_open(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert QUERY_FAILED not in text_of(response)
    assert NOT_SAVED not in text_of(response)


@pytest.mark.parametrize("scenario", scenarios.SCENARIOS, ids=lambda s: s["id"])
def test_every_screen_opens_for_its_role(client, sign_in, scenario):
    sign_in("user" if scenario["group"] == "rider" else "planner")
    response = client.get(address(scenario["endpoint"]))
    page = text_of(response)
    words = html.unescape(re.sub(r"<[^>]+>", "", response.get_data(as_text=True)))  # the page without its tags
    assert response.status_code == 200
    assert QUERY_FAILED not in page and NOT_SAVED not in page
    assert scenario["title"] in page
    for name in scenario["sql"]:  # the SQL panel shows each statement the screen is built on, as written
        assert f"<code>{name}</code>" in page
        assert sqlfile.load(name).text in words


def test_the_sql_panel_shows_the_values_that_went_in(client, sign_in, accounts):
    sign_in("user")
    page = text_of(client.get("/rider/departures"))
    assert "<code>:travel_date</code> = 2026-12-15" in page
    assert f"<code>:user_id</code> = {accounts['user'][0]['user_id']}" in page


def test_menus_ask_for_an_account(client):
    response = client.get("/rider/departures")
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/sign-in")
    assert "next=/rider/departures" in response.headers["Location"].replace("%2F", "/")


def test_riders_and_planners_are_kept_apart(client, sign_in):
    sign_in("user")
    assert client.get("/rider").status_code == 200
    assert client.get("/planner").status_code == 403
    assert client.get("/planner/hubs").status_code == 403
    client.post("/sign-out")
    sign_in("planner")
    assert client.get("/planner").status_code == 200
    assert client.get("/rider/departures").status_code == 403


def test_admins_get_both_menus(client, sign_in):
    sign_in("admin")
    assert client.get("/rider").status_code == 200
    assert client.get("/planner").status_code == 200


def test_sign_in_lands_on_the_right_menu(client, sign_in):
    assert sign_in("user").headers["Location"] == "/rider"
    client.post("/sign-out")
    assert sign_in("planner").headers["Location"] == "/planner"


def test_next_only_leads_back_into_the_app(client, accounts):
    rider = accounts["user"][0]["email"]
    inside = client.post("/sign-in", data={"email": rider, "next": "/rider/alerts"})
    assert inside.headers["Location"] == "/rider/alerts"
    client.post("/sign-out")
    outside = client.post("/sign-in", data={"email": rider, "next": "//example.com/"})
    assert outside.headers["Location"] == "/rider"


def test_an_account_outside_the_saved_data_is_turned_away(client):
    response = client.post("/sign-in", data={"email": "nobody@example.com"})
    assert response.status_code == 200
    assert NOT_SAVED in text_of(response)
    assert client.get("/rider").status_code == 302


def test_transfers_open_on_a_saved_stop_that_has_one(client, sign_in, accounts):
    """One of the three listed riders has a cross-agency transfer. Their screen opens on it."""
    shown = []
    for which in range(len(accounts["user"])):
        sign_in("user", which)
        shown.append("Run by" in text_of(client.get("/rider/transfers")))
        client.post("/sign-out")
    assert any(shown)


def test_one_schedule_version_is_called_out_on_the_change_screen(client, sign_in):
    sign_in("planner")
    assert "Only one schedule version is loaded" in text_of(client.get("/planner/service-change"))


def a_trip(client) -> str:
    """A trip the signed-in rider can report: the first one on their commute screen."""
    found = re.search(r'href="/rider/delays\?trip=([^"&]+)"', client.get("/rider/commute").get_data(as_text=True))
    assert found, "the commute screen links each trip to the delay form"
    return html.unescape(found.group(1))


def test_a_report_is_not_stored_while_the_app_shows_saved_data(client, sign_in):
    sign_in("user")
    trip = a_trip(client)
    assert "Report this trip" in text_of(client.get("/rider/delays", query_string={"trip": trip}))
    sent = client.post("/rider/delays", data={"trip": trip, "delay": "25", "crowding": "4", "comment": "late"})
    assert sent.status_code == 302
    assert "The report wasn't saved, because the app is showing saved data." in text_of(client.get(sent.headers["Location"]))


@pytest.mark.parametrize("minutes", ["", "soon", "-5", "241", "1e2", "9999"])
def test_a_delay_report_needs_whole_minutes(client, sign_in, minutes):
    sign_in("user")
    response = client.post("/rider/delays", data={"trip": a_trip(client), "delay": minutes})
    assert response.status_code == 400
    assert "from 0 to 240" in text_of(response)


class Live:
    """Stands in for the live database: answers reads from the saved data and remembers writes."""

    kind = "db"
    meta: dict = {}

    def __init__(self):
        self.writes: list[tuple[str, dict]] = []

    def run(self, name, params):
        if not name.startswith("count:") and sqlfile.load(name).kind == "write":
            self.writes.append((name, dict(params)))
            return [{"report_id": 1}], 1.0
        return open_recorded("sample").run(name, params)

    def close(self):
        pass


@pytest.fixture()
def live(client):
    database = Live()
    web.app.config.update(HEADWAY_SOURCE_FACTORY=lambda: database,
                          HEADWAY_CLOCK=parse_local(open_recorded("sample").meta["as_of"]))
    return database


def test_on_the_database_a_report_runs_create_delay_report(client, sign_in, accounts, live):
    sign_in("user")
    trip = a_trip(client)
    sent = client.post("/rider/delays", data={"trip": trip, "delay": "7", "crowding": "2",
                                              "comment": "Stuck at the light <b>again</b>", "user_id": "999"})
    assert sent.status_code == 302
    assert "Report sent." in text_of(client.get(sent.headers["Location"]))
    name, values = live.writes[-1]
    assert name == "create_delay_report"
    assert values["user_id"] == accounts["user"][0]["user_id"]   # from the session, never from the form
    assert (values["trip_id"], values["delay_minutes"], values["crowding_level"]) == (trip, 7, 2)
    assert values["comment"] == "Stuck at the light <b>again</b>"


def test_a_report_on_a_trip_that_does_not_exist_is_refused(client, sign_in, live):
    sign_in("user")
    web.app.config.update(HEADWAY_SOURCE_FACTORY=lambda: EmptyTrip(live))
    assert client.post("/rider/delays", data={"trip": "no-such-trip", "delay": "5"}).status_code == 404
    assert not live.writes


class EmptyTrip:
    """The live stand-in, with no row for the trip that was asked about."""

    kind, meta = "db", {}

    def __init__(self, inner):
        self.inner = inner

    def run(self, name, params):
        if name in ("trip_route", "trip_timetable"):
            return [], 1.0
        return self.inner.run(name, params)

    def close(self):
        pass


class TwoFeeds:
    """The saved data, plus a second schedule version from another publisher."""

    kind = "db"
    meta: dict = {}

    def run(self, name, params):
        saved = open_recorded("sample")
        if name == "list_feeds":
            rows, ms = saved.run(name, params)
            return rows + [dict(rows[0], feed_id=2, publisher="Another Agency", version="other-1")], ms
        if name == "trip_route":
            other = dict(feed_id=2, trip_id=params["trip_id"], headsign="Elsewhere", route_id="X9", short_name="X9",
                         long_name=None, route_type=3, agency="Another Agency")
            if params["trip_id"] == "X9-1":          # a trip only the second version has
                return [other], 1.0
            rows, ms = saved.run(name, params)       # a trip ID both versions use
            return rows + [other], ms
        return saved.run(name, params)

    def close(self):
        pass


def test_a_trip_is_found_in_whichever_schedule_version_has_it(client, sign_in):
    sign_in("user")
    trip = a_trip(client)
    web.app.config.update(HEADWAY_SOURCE_FACTORY=TwoFeeds,
                          HEADWAY_CLOCK=parse_local(open_recorded("sample").meta["as_of"]))

    # a link that names only the trip lands on the version that has it
    elsewhere = text_of(client.get("/rider/delays?trip=X9-1"))
    assert 'name="feed" value="2"' in elsewhere and "to Elsewhere" in elsewhere
    assert 'aria-current="true">Another Agency, other-1</a>' in elsewhere

    # a trip ID that two versions share opens in the version in effect, unless the link names the other
    assert 'name="feed" value="1"' in text_of(client.get(f"/rider/delays?trip={trip}"))
    assert 'name="feed" value="2"' in text_of(client.get(f"/rider/delays?feed=2&trip={trip}"))


class NoServicesOn:
    """The saved data, from a database where services_on() was never created."""

    kind = "db"
    meta: dict = {}

    def run(self, name, params):
        if name == "helper_functions":
            return [dict(services_on=False, current_feeds=True)], 1.0
        return open_recorded("sample").run(name, params)

    def close(self):
        pass


def test_the_data_page_names_a_missing_helper_function_and_the_screens_it_stops(client):
    assert "The database is missing" not in text_of(client.get("/data"))
    web.app.config.update(HEADWAY_SOURCE_FACTORY=NoServicesOn,
                          HEADWAY_CLOCK=parse_local(open_recorded("sample").meta["as_of"]))
    page = text_of(client.get("/data"))
    assert "The database is missing <code>services_on()</code>." in page
    assert "R1, R2, P2, P6 and some of the pickers show the PostgreSQL error until it exists." in page


def test_forms_need_their_token(client, accounts):
    web.app.config.update(HEADWAY_CSRF=True)
    rider = accounts["user"][0]["email"]
    assert client.post("/sign-in", data={"email": rider}).status_code == 400
    token = re.search(r'name="csrf" value="([^"]+)"', client.get("/sign-in").get_data(as_text=True)).group(1)
    assert client.post("/sign-in", data={"email": rider, "csrf": token}).status_code == 302


def test_the_saved_clock_is_fixed_at_the_moment_it_describes(client):
    as_of = open_recorded("sample").meta["as_of"]
    assert fmt.moment(as_of) in text_of(client.get("/data"))


def test_pages_carry_the_security_headers(client):
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_an_unknown_address_is_a_404(client):
    response = client.get("/no-such-page")
    assert response.status_code == 404
    assert "no page at this address" in text_of(response)


def test_the_connection_check_says_when_there_is_no_database(client, monkeypatch):
    import db  # noqa: F401  db.py reads .env.local when it loads, so load it before taking the address away
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    response = client.get("/test-db")
    assert response.status_code == 503
    assert "POSTGRES_URL isn't set" in text_of(response)


# ---- failures ------------------------------------------------------------------
class Failing:
    """The saved data standing in for a database where one statement, or the connection, fails."""

    kind = "db"
    meta: dict = {}

    def __init__(self, broken: str | None = None, unreachable: bool = False):
        self.broken, self.unreachable = broken, unreachable

    def run(self, name, params):
        if self.unreachable:
            raise QueryError(name, "connection refused", headline=UNREACHABLE)
        if name == self.broken:
            raise QueryError(name, 'function services_on(date) does not exist')
        return open_recorded("sample").run(name, params)

    def close(self):
        pass


@pytest.fixture()
def failing(client):
    """Swap the data source for one that fails, with the clock at the saved data's own time."""
    def use(**how):
        web.app.config.update(HEADWAY_SOURCE_FACTORY=lambda: Failing(**how),
                              HEADWAY_CLOCK=parse_local(open_recorded("sample").meta["as_of"]))
    return use


def test_a_failed_query_is_shown_on_its_screen_and_nowhere_else(client, sign_in, failing):
    sign_in("user")
    failing(broken="r1_next_departures")
    response = client.get("/rider/departures")
    page = text_of(response)
    assert response.status_code == 200
    assert "The query didn't run." in page
    assert "function services_on(date) does not exist" in page
    assert "<code>r1_next_departures</code>" in page
    assert QUERY_FAILED not in text_of(client.get("/rider/alerts"))


@pytest.mark.parametrize("path", ["/", "/data", "/sign-in"])
def test_pages_still_open_when_the_database_is_down(client, failing, path):
    failing(unreachable=True)
    response = client.get(path)
    assert response.status_code == 200
    assert UNREACHABLE in text_of(response)


class Renamed:
    """The saved data, with one column of one statement missing, as after a rename in queries.sql."""

    kind = "db"
    meta: dict = {}

    def __init__(self, name: str, column: str):
        self.name, self.column = name, column

    def run(self, name, params):
        try:
            rows, ms = open_recorded("sample").run(name, params)
        except NotRecorded:
            if name != self.name:
                raise
            rows, ms = [dict.fromkeys(scenarios.COLUMNS[name], 1)], 1.0   # a search the saved data doesn't hold
        if name == self.name:
            rows = [{key: value for key, value in row.items() if key != self.column} for row in rows]
        return rows, ms

    def close(self):
        pass


@pytest.mark.parametrize("name", sorted(scenarios.COLUMNS))
def test_a_renamed_column_is_reported_on_the_page(client, sign_in, accounts, name):
    """Every page still opens when a statement stops returning a column the page reads."""
    as_of = parse_local(open_recorded("sample").meta["as_of"])
    column = scenarios.COLUMNS[name][-1]
    shown = ""
    for role, paths in (("user", ["/", "/data", "/sign-in"] + [address(e) for e in RIDER_PAGES]),
                        ("planner", [address(e) for e in PLANNER_PAGES])):
        web.app.config.update(HEADWAY_SOURCE_FACTORY=None, HEADWAY_CLOCK=None)
        sign_in(role, 2 if role == "user" else 0)     # the third rider has a transfer to show
        if role == "user":
            paths = paths + [f"/rider/delays?trip={a_trip(client)}", "/rider/transfers?q=st"]
        web.app.config.update(HEADWAY_SOURCE_FACTORY=lambda: Renamed(name, column), HEADWAY_CLOCK=as_of)
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, f"{path} failed without {name}.{column}"
            shown += text_of(response)
        client.post("/sign-out")
    if name == "find_user_by_email":   # only sign-in runs it
        response = client.post("/sign-in", data={"email": accounts["user"][0]["email"]})
        assert response.status_code == 200
        shown += text_of(response)
    assert "A column this page reads is missing." in shown
    assert f"{name} doesn't return {column}" in shown


RIDER_PAGES = [s["endpoint"] for s in scenarios.SCENARIOS if s["group"] == "rider"]
PLANNER_PAGES = [s["endpoint"] for s in scenarios.SCENARIOS if s["group"] == "planner"]
RUN_ON_A_GET = sorted((set(scenarios.USED_BY) | set(scenarios.LOOKUPS) | {q.name for q in sqlfile.support()})
                      - {"create_delay_report", "find_user_by_email", "search_stops", "stop_details"})


@pytest.mark.parametrize("broken", RUN_ON_A_GET + ["count:trip"])
def test_no_single_failed_query_takes_a_page_down(client, sign_in, failing, broken):
    sign_in("user")
    trip = a_trip(client)
    failing(broken=broken)
    shown = ""
    for path in ["/", "/data", "/sign-in", f"/rider/delays?trip={trip}"] + [address(e) for e in RIDER_PAGES]:
        response = client.get(path)
        assert response.status_code == 200, path
        shown += response.get_data(as_text=True)
    client.post("/sign-out")

    web.app.config.update(HEADWAY_SOURCE_FACTORY=None, HEADWAY_CLOCK=None)
    sign_in("planner")
    failing(broken=broken)
    for path in [address(e) for e in PLANNER_PAGES]:
        response = client.get(path)
        assert response.status_code == 200, path
        shown += response.get_data(as_text=True)
    # the failure is reported somewhere: in a panel, or as "not found" on the data page
    assert QUERY_FAILED in shown or "not found" in shown, f"nothing on any page says {broken} failed"
