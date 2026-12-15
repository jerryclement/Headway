"""The app, queries.sql and the saved data agree with each other. No database is needed."""
from __future__ import annotations

import ast
import json
import re

import pytest

from headway import config, scenarios, sqlfile

APP = (config.ROOT / "app.py").read_text(encoding="utf-8")
TEAM_TEXT = sqlfile.TEAM_FILE.read_text(encoding="utf-8")
SAVED = json.loads(config.recording_path("sample").read_text(encoding="utf-8"))


def asked_in_app() -> list[tuple[str, set[str]]]:
    """Every ask("name", key=value, ...) call in app.py: the statement name and the values passed."""
    calls = []
    for node in ast.walk(ast.parse(APP)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ask"
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            calls.append((node.args[0].value, {keyword.arg for keyword in node.keywords}))
    return calls


ASKED = asked_in_app()


def test_the_app_asks_for_statements():
    assert len(ASKED) > 20, "the scan of app.py found too few ask() calls to be right"


@pytest.mark.parametrize("name,given", ASKED, ids=[name for name, _ in ASKED])
def test_the_app_gives_every_statement_its_values(name, given):
    """Each ask() names a statement that exists and passes a value for every :name in it."""
    query = sqlfile.load(name)
    missing = set(query.params) - given
    assert not missing, f"app.py runs {name} without a value for {sorted(missing)}"


@pytest.mark.parametrize("scenario", scenarios.SCENARIOS, ids=lambda s: s["id"])
def test_every_scenario_runs_statements_from_the_team_file(scenario):
    for name in scenario["sql"]:
        assert sqlfile.load(name).file == "queries.sql", f"{scenario['id']} should run {name} from queries.sql"


def test_each_scenario_statement_is_run_by_its_screen():
    asked = {name for name, _ in ASKED}
    for scenario in scenarios.SCENARIOS:
        for name in scenario["sql"]:
            assert name in asked, f"{scenario['id']} lists {name}, but app.py never runs it"


def test_the_lookups_on_the_data_page_are_in_the_team_file_and_used():
    asked = {name for name, _ in ASKED}
    for name in scenarios.LOOKUPS:
        assert sqlfile.load(name).file == "queries.sql"
        assert name in asked, f"the data page says a screen uses {name}, but app.py never runs it"


def test_every_read_from_the_team_file_has_its_columns_listed():
    """A page reads columns by name. Listing them lets a rename in queries.sql show up as a message."""
    reads = {name for name, _ in ASKED if sqlfile.load(name).file == "queries.sql" and sqlfile.load(name).kind == "read"}
    assert reads == set(scenarios.COLUMNS)


def test_the_saved_data_has_every_column_the_pages_read():
    for key, entry in SAVED["calls"].items():
        name = key.partition(" ")[0]
        if entry["rows"] and name in scenarios.COLUMNS:
            absent = set(scenarios.COLUMNS[name]) - set(entry["columns"])
            assert not absent, f"{name} was saved without {sorted(absent)}"


def test_the_only_write_the_app_runs_is_the_delay_report():
    writes = {name for name, _ in ASKED if sqlfile.load(name).kind != "read"}
    assert writes == {"create_delay_report"}


def test_user_ids_come_from_the_session():
    """queries.sql says IDs such as :user_id must come from the signed-in session, not a form field."""
    for node in ast.walk(ast.parse(APP)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ask":
            for keyword in node.keywords:
                if keyword.arg == "user_id":
                    source = ast.unparse(keyword.value)
                    assert source in ("me()['id']", "user['id']"), f"user_id is set from {source}"


def test_statements_are_kept_as_written():
    for query in sqlfile.team():
        assert query.text in TEAM_TEXT.replace("\r\n", "\n"), f"{query.name} was changed on the way in"
        without_casts = query.runnable.replace("::", "")
        for name in query.params:
            assert f"%({name})s" in query.runnable
            assert not re.search(rf":{name}\b", without_casts), f":{name} was left in {query.name}"


def test_time_formats_and_casts_are_not_read_as_values():
    departures = sqlfile.load("r1_next_departures")
    assert set(departures.params) == {"travel_date", "user_id", "after_time"}
    assert "'HH24:MI'" in departures.runnable
    for query in sqlfile.team() + sqlfile.support():
        assert not {"MI", "int", "date", "time", "text"} & set(query.params), query.name


def test_the_helper_functions_are_read_whole():
    for name, function in (("fn_services_on", "services_on"), ("fn_current_feeds", "current_feeds")):
        query = sqlfile.load(name)
        assert query.kind == "setup"
        assert query.text.startswith(f"CREATE OR REPLACE FUNCTION {function}(p_date date)")
        assert query.text.rstrip().endswith("$$")
        assert query.params == ()


def test_statements_are_sorted_into_reads_and_writes():
    kinds = {query.name: query.kind for query in sqlfile.team()}
    assert kinds["create_delay_report"] == "write"
    assert kinds["delete_alert"] == "write"
    assert kinds["update_profile"] == "write"
    assert all(kinds[name] == "read" for scenario in scenarios.SCENARIOS for name in scenario["sql"]
               if name != "create_delay_report")
    assert all(query.kind == "read" for query in sqlfile.support())


def test_the_apps_own_lookups_do_not_shadow_the_team_file():
    team = {query.name for query in sqlfile.team()}
    assert not team & {query.name for query in sqlfile.support()}


# ---- the saved copy of the seed data ----------------------------------------------
def test_the_saved_data_holds_no_password_hashes():
    text = config.recording_path("sample").read_text(encoding="utf-8")
    assert "password_hash" not in text
    assert "TEST_ONLY_NO_LOGIN" not in text


def test_the_saved_data_only_replays_reads_with_the_right_values():
    for key in SAVED["calls"]:
        name, _, values = key.partition(" ")
        if name.startswith("count:"):
            assert name.split(":", 1)[1] in config.TABLES
            continue
        query = sqlfile.load(name)
        assert query.kind == "read", f"{name} is a write and should not be in the saved data"
        assert set(json.loads(values)) == set(query.params), f"{name} was saved with different values than it takes now"


def test_the_saved_data_was_made_from_the_sql_in_the_repo():
    """Fails when queries.sql is edited after the saved results were made.

    To fix it, save them again from a database that has the seed data:
        python tools/snapshot.py --out sample --at 2026-12-15T06:20
    """
    changed = [name for name, mark in SAVED["meta"]["statements"].items() if sqlfile.load(name).mark != mark]
    assert not changed, f"edited since the saved data was made: {changed}. See this test's docstring."


def test_the_saved_data_covers_every_scenario_statement():
    saved = {key.partition(" ")[0] for key in SAVED["calls"]}
    for scenario in scenarios.SCENARIOS:
        for name in scenario["sql"]:
            if sqlfile.load(name).kind == "read":
                assert name in saved, f"{scenario['id']} has no saved result for {name}"
