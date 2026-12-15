"""The small pieces: the SQL file reader, formatting, the clock, row shaping and the data sources."""
from __future__ import annotations

import datetime as dt
import decimal
import json

import pytest

import app as web
from headway import config, fmt, highlight, shape, sqlfile
from headway.clock import PACIFIC, Clock, parse_local
from headway.sources import Database, QueryError, Recorded, Recorder, call_key, plain

# ---- reading a .sql file -------------------------------------------------------
EXAMPLE = """\
-- A file in the layout queries.sql uses.

-- name: by_name  [COMPLEX]
-- Purpose (R9): Finds stops by name;
-- the second line of the purpose.
SELECT s.stop_id, to_char(now(), 'HH24:MI') AS at, 'a;b :not_a_value' AS note   -- ends at :nowhere;
FROM stop s
WHERE s.name LIKE '%' || :search_text || '%' AND s.feed_id = :feed_id::int
  AND s.stop_id <> :search_text
ORDER BY 1;

SELECT 'a second statement under the same name is ignored';

-- name: add_stop
-- Purpose: Saves a stop.
INSERT INTO saved_stop (user_id, stop_id) VALUES (:user_id, :stop_id) RETURNING updated_at;

-- name: fn_double
CREATE OR REPLACE FUNCTION double(n integer) RETURNS integer LANGUAGE sql AS $$
    SELECT n * 2; -- a semicolon inside the body
$$;

-- name: by_name
SELECT 'a second statement with a name already used is ignored';

-- name: last_one
SELECT updated_at, deleted FROM audit_log WHERE note = 'DELETE me'
"""


@pytest.fixture()
def example(tmp_path):
    path = tmp_path / "example.sql"
    path.write_text(EXAMPLE, encoding="utf-8")
    return sqlfile._parse(path)


def test_a_statement_is_found_by_name_with_its_purpose_and_tags(example):
    query = example["by_name"]
    assert query.purpose == "Finds stops by name; the second line of the purpose."
    assert query.tags == ("COMPLEX",) and query.scenario
    assert query.file == "example.sql"
    assert query.text.startswith("SELECT s.stop_id") and query.text.endswith("ORDER BY 1")


def test_only_real_values_are_rewritten(example):
    query = example["by_name"]
    assert query.params == ("search_text", "feed_id")            # in order of first use, each once
    assert "'%%' || %(search_text)s || '%%'" in query.runnable   # a bare % is doubled for psycopg
    assert "%(feed_id)s::int" in query.runnable                  # the cast is left alone
    assert "'HH24:MI'" in query.runnable                         # so is a time format
    assert "'a;b :not_a_value'" in query.runnable                # and a string
    assert "-- ends at :nowhere;" in query.runnable              # and a comment


def test_kinds_are_told_apart(example):
    assert example["by_name"].kind == "read"
    assert example["add_stop"].kind == "write"
    assert example["fn_double"].kind == "setup"
    # a column called updated_at and the word DELETE inside a string don't make a read a write
    assert example["last_one"].kind == "read"


def test_a_function_body_is_kept_whole(example):
    function = example["fn_double"]
    assert function.text.endswith("$$") and "SELECT n * 2; -- a semicolon inside the body" in function.text
    assert function.params == ()


def test_a_statement_without_a_closing_semicolon_still_loads(example):
    assert example["last_one"].text.endswith("'DELETE me'")


def test_the_first_statement_with_a_name_wins(example):
    assert list(example) == ["by_name", "add_stop", "fn_double", "last_one"]
    assert "ignored" not in example["by_name"].text


def test_the_mark_ignores_spacing_and_line_endings(tmp_path):
    one, two = tmp_path / "one.sql", tmp_path / "two.sql"
    one.write_text("-- name: q\nSELECT a,\n       b\nFROM t;\n", encoding="utf-8")
    two.write_bytes(b"-- name: q\r\nSELECT a,\r\n  b\r\nFROM t;\r\n")
    assert sqlfile._parse(one)["q"].mark == sqlfile._parse(two)["q"].mark
    two.write_text("-- name: q\nSELECT a, c\nFROM t;\n", encoding="utf-8")
    assert sqlfile._parse(one)["q"].mark != sqlfile._parse(two)["q"].mark


def test_an_unknown_name_says_so():
    with pytest.raises(LookupError, match="No statement named nope"):
        sqlfile.load("nope")


# ---- formatting ----------------------------------------------------------------
def test_times_read_as_a_rider_would_say_them():
    assert fmt.clock_time(27600) == "7:40 AM"
    assert fmt.clock_time(0) == "12:00 AM"
    assert fmt.clock_time(12 * 3600) == "12:00 PM"
    assert fmt.clock_time(25 * 3600 + 5 * 60) == "1:05 AM"    # a trip that runs past midnight
    assert fmt.clock_time(None) == ""
    assert fmt.hhmm("16:30") == "4:30 PM"
    assert fmt.hhmm("24:10") == "12:10 AM"
    assert fmt.hhmm(None) == "" and fmt.hhmm("soon") == ""
    assert fmt.hhmm_seconds("06:30") == 23400
    assert fmt.time_of_day("07:00:00") == "7:00 AM"
    assert fmt.hour_label(5) == "5a" and fmt.hour_label(12) == "12p" and fmt.hour_label(24) == "12a"
    assert fmt.hour_long(13) == "1 PM"


def test_waits():
    assert fmt.wait(0) == "now" and fmt.wait(59) == "now"
    assert fmt.wait(6 * 60) == "6 min"
    assert fmt.wait(65 * 60) == "1 hr 5 min"
    assert fmt.wait(120 * 60) == "2 hr"


def test_dates():
    assert fmt.day("2026-12-15") == "Tue, Dec 15"
    assert fmt.day(dt.date(2026, 12, 25)) == "Fri, Dec 25"
    assert fmt.day_year("2026-01-01") == "Jan 1, 2026"
    assert fmt.month_label("2026-12") == "Dec 2026"
    assert fmt.month_label("not a month") == "not a month"
    assert fmt.moment("2026-12-15T15:30:00-08:00") == "Tue, Dec 15 at 3:30 PM"
    assert fmt.moment("2026-12-15T23:30:00+00:00") == "Tue, Dec 15 at 3:30 PM"   # shown in Pacific time
    assert fmt.day("") == "" and fmt.moment("nonsense") == ""


def test_numbers_and_words():
    assert fmt.number(1003328) == "1,003,328"
    assert fmt.number(12.64) == "12.6" and fmt.number(12.0) == "12"
    assert fmt.compact(3840) == "3,840" and fmt.compact(12900) == "12.9K" and fmt.compact(1_003_328) == "1.0M"
    assert fmt.plural(1, "stop") == "1 stop" and fmt.plural(3, "stop") == "3 stops"
    assert fmt.plural(2, "agency", "agencies") == "2 agencies" and fmt.plural(None, "row") == "0 rows"
    assert fmt.names("1, 12,  44 ,") == ["1", "12", "44"]
    assert fmt.mode(4) == "ferry" and fmt.mode(1) == "train" and fmt.mode(3) == "bus" and fmt.mode(None) == "bus"
    assert fmt.mode_word(4) == "Ferry" and fmt.mode_word("x") == "Bus"


def test_routes_sort_the_way_people_count():
    routes = ["10", "2", "Swift Blue", "101", "1"]
    assert sorted(routes, key=fmt.natural_key) == ["1", "2", "10", "101", "Swift Blue"]
    labels = ["Saved stop 10 for rider 3", "Saved stop 2 for rider 3"]
    assert sorted(labels, key=fmt.natural_key) == ["Saved stop 2 for rider 3", "Saved stop 10 for rider 3"]


# ---- the clock -----------------------------------------------------------------
def test_times_are_read_as_pacific():
    assert parse_local("2026-12-15T07:10").utcoffset() == dt.timedelta(hours=-8)
    assert parse_local("2026-07-01T07:10").utcoffset() == dt.timedelta(hours=-7)
    assert parse_local("2026-12-15T15:10:00+00:00").hour == 7
    assert parse_local("") is None and parse_local("tomorrow") is None


def test_a_fixed_clock_answers_in_the_forms_the_queries_take():
    clock = Clock(parse_local("2026-12-15T06:05"), "environment")
    assert clock.today == dt.date(2026, 12, 15)
    assert clock.now_s == 6 * 3600 + 5 * 60
    assert clock.time_text == "06:05"
    assert clock.fixed_by == "environment"
    assert Clock().fixed is None and Clock().fixed_by is None
    assert Clock().now().tzinfo is PACIFIC


# ---- the SQL shown on a screen -------------------------------------------------
def test_shown_sql_is_escaped_and_marked():
    out = str(highlight.sql("SELECT COUNT(*) FROM t WHERE a < :limit AND b = '<b>' -- x > y\n"))
    assert '<span class="k">SELECT</span>' in out
    assert '<span class="f">COUNT</span>(' in out
    assert '<span class="p">:limit</span>' in out
    assert '<span class="s">&#39;&lt;b&gt;&#39;</span>' in out
    assert '<span class="c">-- x &gt; y</span>' in out
    assert "a &lt; " in out and "<b>" not in out


def test_a_cast_is_not_marked_as_a_value():
    out = str(highlight.sql("SELECT :n::int"))
    assert '<span class="p">:n</span>::int' in out


# ---- rows into page shapes -----------------------------------------------------
def test_heat_steps():
    assert [shape.heat_step(n) for n in (0, 1, 2, 3, 4, 5, 8, 9, 12, 13, 40)] == [0, 1, 2, 3, 3, 4, 4, 5, 5, 6, 6]


FEEDS = [dict(feed_id=3, publisher="Metro", valid_start_date="2027-01-01", valid_end_date="2027-12-31"),
         dict(feed_id=2, publisher="Metro", valid_start_date="2026-07-01", valid_end_date="2026-12-31"),
         dict(feed_id=1, publisher="Metro", valid_start_date="2026-01-01", valid_end_date="2026-06-30"),
         dict(feed_id=4, publisher="Harbor", valid_start_date="2027-03-01", valid_end_date=None)]


def test_the_feed_in_effect_is_picked_by_date():
    assert shape.current_feed(FEEDS, "2026-12-15")["feed_id"] == 2
    assert shape.current_feed(FEEDS, "2025-01-01")["feed_id"] == 3      # none in effect: the first listed
    assert shape.current_feed([], "2026-12-15") is None
    assert shape.in_effect(dict(valid_start_date=None, valid_end_date=None), "2026-12-15")


def test_coverage_names_the_versions_on_either_side():
    metro, harbor = shape.coverage(FEEDS, "2026-12-15")
    assert (metro["current"]["feed_id"], metro["later"]["feed_id"], metro["earlier"]["feed_id"]) == (2, 3, 1)
    assert harbor["current"] is None and harbor["later"]["feed_id"] == 4 and harbor["earlier"] is None


def test_bars_are_a_share_of_the_largest():
    rows = shape.bars([dict(v=20.0), dict(v=5), dict(v=None)], "v")
    assert [r["bar"] for r in rows] == [100.0, 25.0, 0.0]
    assert shape.bars([dict(v=0)], "v")[0]["bar"] == 0.0
    assert shape.bars([], "v") == []


def test_departures_are_grouped_under_their_stop():
    saved = [dict(nickname="Home", name="Maple St & Ave 1"), dict(nickname=None, name="Oak St & Ave 2"),
             dict(nickname="Work", name="Pine St & Ave 3")]
    rows = [dict(stop_label="Home", route="1", headsign="Downtown", departs="06:30"),
            dict(stop_label="Home", route="1", headsign="Downtown", departs="07:00"),
            dict(stop_label="Oak St & Ave 2", route="7", headsign=None, departs="24:10")]
    cards = shape.departure_cards(saved, rows, now_s=6 * 3600 + 20 * 60)
    assert [c["label"] for c in cards] == ["Home", "Oak St & Ave 2", "Work"]
    assert [d["wait_s"] for d in cards[0]["departures"]] == [600, 2400]
    assert cards[0]["stop"]["name"] == "Maple St & Ave 1"
    assert cards[1]["departures"][0]["wait_s"] == 24 * 3600 + 600 - (6 * 3600 + 20 * 60)
    assert cards[2]["departures"] == []                              # saved, with nothing left today


def test_commute_trips_are_marked_against_the_clock():
    rows = [dict(departs="06:00", arrives="06:25"), dict(departs="07:00", arrives="07:40"),
            dict(departs="08:00", arrives="08:40")]
    out = shape.commute_trips(rows, now_s=6 * 3600 + 30 * 60)
    assert [r["status"] for r in out] == ["left", "next", "later"]
    assert out[1]["wait_s"] == 1800 and [r["ride_min"] for r in out] == [25, 40, 40]


def test_a_long_trip_list_is_cut_to_the_trips_that_leave_about_now():
    few = [dict(trip_id=f"T{n}", starts=f"{6 + n:02d}:00") for n in range(6)]
    assert shape.trips_near(few, now_s=9 * 3600) == few                       # a short list is left alone
    many = [dict(trip_id=f"T{n}", starts=f"{5 + n // 6:02d}:{n % 6 * 10:02d}") for n in range(108)]   # every 10 min from 5:00
    near = shape.trips_near(many, now_s=8 * 3600)
    assert len(near) == shape.TRIP_PILLS and near[0]["starts"] == "07:30"     # from half an hour back
    late = shape.trips_near(many, now_s=23 * 3600 + 50 * 60)
    assert len(late) == shape.TRIP_PILLS and late[-1] == many[-1]             # near the end: the last ones
    kept = shape.trips_near(many, now_s=8 * 3600, keep="T2")
    assert kept[0]["trip_id"] == "T2" and len(kept) == shape.TRIP_PILLS + 1   # the picked trip stays listed


def test_alerts_split_what_they_affect():
    rows = [dict(severity="SEVERE", affects="Route 12, Stop Maple St & Ave 1, Route 2", headline="x"),
            dict(severity=None, affects=None, headline="y"), dict(severity="odd", affects="Everything", headline="z")]
    severe, plain_one, odd = shape.alerts(rows)
    assert severe["kind"] == "severe" and severe["label"] == "Severe"
    assert severe["routes"] == ["2", "12"] and severe["stops"] == ["Maple St & Ave 1"]
    assert plain_one["kind"] == "info" and plain_one["routes"] == [] and plain_one["stops"] == []
    assert odd["kind"] == "info" and odd["other"] == ["Everything"]


def test_trips_per_hour_become_a_grid():
    rows = [dict(agency="Metro Transit", route="2", service_hour=6, trips=1),
            dict(agency="Metro Transit", route="2", service_hour=9, trips=5),
            dict(agency="Metro Transit", route="10", service_hour=7, trips=2),
            dict(agency="Harbor Ferries", route="60", service_hour=6, trips=1)]
    grid = shape.frequency_grid(rows)
    assert grid["hours"] == [6, 7, 8, 9]
    assert list(grid["agencies"]) == ["Harbor Ferries", "Metro Transit"]
    assert [r["route"] for r in grid["agencies"]["Metro Transit"]] == ["2", "10"]
    assert [c["trips"] for c in grid["agencies"]["Metro Transit"][0]["cells"]] == [1, 0, 0, 5]
    assert (grid["routes"], grid["trips"]) == (3, 9)
    assert grid["busiest"] == dict(route="2", hour=9, trips=5)
    assert shape.frequency_grid([]) is None


def test_service_spans_share_one_time_axis():
    rows = [dict(route="1", day_type="Weekday", first_trip="06:30", last_trip="17:28"),
            dict(route="1", day_type="Saturday", first_trip="09:00", last_trip="09:00"),
            dict(route="2", day_type="Weekday", first_trip="06:00", last_trip="18:00"),
            dict(route="3", day_type="Weekday", first_trip=None, last_trip=None)]
    chart = shape.span_chart(rows)
    assert [r["route"] for r in chart["routes"]] == ["1", "2"]
    one = chart["routes"][0]
    assert [d["day_type"] for d in one["days"]] == ["Weekday", "Saturday", "Sunday"]
    assert one["days"][1]["row"]["one_trip"] and one["days"][2]["row"] is None      # no Sunday service: a gap
    whole_day = chart["routes"][1]["days"][0]["row"]
    assert whole_day["left"] == 0 and 0 < whole_day["width"] <= 100
    assert chart["ticks"][0]["left"] == 0 and chart["ticks"][-1]["left"] <= 100
    assert shape.span_chart([]) is None


def test_service_changes_are_counted_and_sized():
    rows = [dict(route="1", old_trips=6, new_trips=6, change="unchanged"),
            dict(route="2", old_trips=0, new_trips=4, change="added"),
            dict(route="3", old_trips=8, new_trips=0, change="removed"),
            dict(route="4", old_trips=6, new_trips=8, change="increased"),
            dict(route="5", old_trips=6, new_trips=5, change="reduced"),
            dict(route="6", old_trips=None, new_trips=None, change="something new")]
    out = shape.change_rows(rows)
    assert out["counts"] == {"new": 1, "cut": 1, "more": 1, "fewer": 1, "same": 2}
    assert (out["old_total"], out["new_total"]) == (26, 23)
    assert [r["diff"] for r in out["rows"]] == [0, 4, -8, 2, -1, 0]
    assert out["rows"][2]["bar"] == 100.0 and out["rows"][1]["bar"] == 50.0
    assert out["rows"][5]["status_label"] == "something new"
    assert shape.change_rows([])["counts"]["same"] == 0


# ---- data sources --------------------------------------------------------------
def test_database_values_become_plain_ones():
    assert plain(decimal.Decimal("12.60")) == 12.6 and plain(decimal.Decimal("3")) == 3
    assert plain(dt.date(2026, 12, 15)) == "2026-12-15"
    assert plain(dt.time(7, 0)) == "07:00:00"
    assert plain(dt.datetime(2026, 12, 15, 23, 30, tzinfo=dt.timezone.utc)) == "2026-12-15T15:30:00-08:00"
    assert plain("text") == "text" and plain(None) is None


def test_a_result_is_filed_under_its_statement_and_values():
    key = call_key("r1_next_departures", dict(user_id=1, travel_date=dt.date(2026, 12, 15), after_time="06:20"))
    assert key == 'r1_next_departures {"after_time": "06:20", "travel_date": "2026-12-15", "user_id": 1}'
    assert key == call_key("r1_next_departures", dict(after_time="06:20", user_id=1, travel_date="2026-12-15"))


class FakeDatabase:
    def run(self, name, params):
        if name == "find_user_by_email":
            return [dict(user_id=1, email=params["email"], role="user", password_hash="secret")], 1.234
        if name == "create_delay_report":
            return [dict(report_id=7)], 2.0
        return [dict(n=5)], 0.4


def test_a_recording_leaves_out_writes_and_password_hashes(tmp_path):
    recorder = Recorder(FakeDatabase())
    rows, _ = recorder.run("find_user_by_email", {"email": "a@example.com"})
    assert rows[0]["password_hash"] == "secret"                 # the caller still gets the whole row
    recorder.run("create_delay_report", {"user_id": 1})
    recorder.run("count:trip", {})
    path = tmp_path / "kind" / "recording.json"
    recorder.save(path, dict(as_of="2026-12-15T06:20-08:00"))
    text = path.read_text(encoding="utf-8")
    assert "secret" not in text and "password_hash" not in text and "create_delay_report" not in text

    saved = Recorded(path, "snapshot")
    assert saved.meta["as_of"] == "2026-12-15T06:20-08:00"
    assert saved.run("find_user_by_email", {"email": "a@example.com"})[0] == [dict(user_id=1, email="a@example.com", role="user")]
    assert saved.run("count:trip", {})[0] == [dict(n=5)]
    with pytest.raises(Exception) as missing:
        saved.run("find_user_by_email", {"email": "someone.else@example.com"})
    assert type(missing.value).__name__ == "NotRecorded"


def test_the_database_source_refuses_before_it_connects():
    database = Database("postgresql://nobody@127.0.0.1:1/none")
    with pytest.raises(QueryError, match="No statement named made_up"):
        database.run("made_up", {})
    with pytest.raises(QueryError, match="No value was given for :feed_id"):
        database.run("routes_by_agency", {})
    with pytest.raises(QueryError, match="not a Headway table"):
        database.run("count:pg_user", {})
    assert database._conn is None


# ---- settings ------------------------------------------------------------------
def test_the_team_database_address_is_read_first(monkeypatch):
    monkeypatch.setenv("POSTGRES_URL", "postgresql://team")
    monkeypatch.setenv("DATABASE_URL", "postgresql://other")
    assert config.database_url() == "postgresql://team"
    monkeypatch.delenv("POSTGRES_URL")
    assert config.database_url() == "postgresql://other"
    monkeypatch.delenv("DATABASE_URL")
    assert config.database_url() is None


def test_the_data_mode_follows_what_is_set(monkeypatch, tmp_path):
    for name in ("HEADWAY_DATA", "POSTGRES_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert config.data_mode() == "sample"                       # nothing set, nothing saved
    (tmp_path / "snapshot").mkdir()
    (tmp_path / "snapshot" / "recording.json").write_text("{}", encoding="utf-8")
    assert config.data_mode() == "snapshot"                     # a snapshot has been saved
    monkeypatch.setenv("POSTGRES_URL", "postgresql://team")
    assert config.data_mode() == "db"                           # a database address wins over it
    monkeypatch.setenv("HEADWAY_DATA", "Sample ")
    assert config.data_mode() == "sample"                       # and the switch wins over both
    monkeypatch.setenv("HEADWAY_DATA", "nonsense")
    assert config.data_mode() == "db"


# ---- helpers in app.py ---------------------------------------------------------
def test_next_stays_on_this_site():
    assert web.safe_next("/rider/alerts?x=1") == "/rider/alerts?x=1"
    for bad in (None, "", "https://example.com/", "//example.com/", "/\\example.com", "rider"):
        assert web.safe_next(bad) is None


def test_the_later_schedule_is_counted_on_the_same_weekday():
    tuesday = dt.date(2026, 12, 15)
    assert web.same_weekday_on_or_after(tuesday, dt.date(2027, 1, 1)) == dt.date(2027, 1, 5)
    assert web.same_weekday_on_or_after(tuesday, tuesday) == tuesday


def test_a_failed_result_is_still_a_result():
    failed = web.Result("p1_transfer_hubs", error="relation \"stop\" does not exist")
    assert bool(failed) and not failed.ok and failed.first is None and len(failed) == 0
    assert failed.reason == 'PostgreSQL said: relation "stop" does not exist'
    down = web.Result("p1_transfer_hubs", error="connection refused", headline="The database couldn't be reached.")
    assert down.reason == "The database couldn't be reached. connection refused"
    assert web.Result("x", rows=[dict(n=1)]).first == dict(n=1) and web.Result("x", missing=True).ok is False


def test_the_saved_copy_names_the_time_it_describes():
    meta = json.loads(config.recording_path("sample").read_text(encoding="utf-8"))["meta"]
    assert parse_local(meta["as_of"]) is not None and meta["kind"] == "sample"
