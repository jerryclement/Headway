# Headway

Headway is Team 2's CSS 475 project: a multi-agency transit database in PostgreSQL with a Flask web app on top. The app has five rider screens (R1 to R5) and six planner screens (P1 to P6), one for each scenario in the proposal.

Each screen runs a named statement from `queries.sql`, as written, and shows that SQL under its results. The app holds no scenario SQL of its own.

## What is in the repo

```
app.py              the Flask app: routes, sign-in, and ask(), which runs one named statement
db.py               the connection helper behind /test-db
queries.sql         every statement the screens run, each under a "-- name:" line
database/           schema.sql, seed_GTFS.sql and seeds.sql
headway/            the SQL file reader, the data sources, the clock, formatting and chart shaping
templates/          the pages: rider/, planner/ and the shared layout
public/static/      CSS, one small script, fonts and icons
data/sample/        results saved from the seed data, so the app runs with no database
tools/              check_queries.py and snapshot.py
tests/              checks that run on the saved data
```

## Run it on a laptop

To run the app, open a terminal in the repo folder, create a virtual environment, install the requirements and start Flask. It was tested on Python 3.11, 3.12 and 3.13.

Windows (PowerShell):

```
cd path\to\Headway
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m flask --app app run --debug
```

macOS or Linux:

```
cd path/to/Headway
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m flask --app app run --debug
```

Then open http://127.0.0.1:5000 and pick an account on the sign-in page. If port 5000 is taken, which is common on a Mac, add `--port 5001`.

With nothing else set up, the app runs on the saved copy of the seed data. A bar under the header says so.

The commands further down are written as `python ...`. Use the virtual environment's Python for them, as above.

## Where the rows come from

One setting, `HEADWAY_DATA`, decides where the screens get their rows. The pages and the SQL are the same in all three modes.

| `HEADWAY_DATA` | The screens read | Use it when |
|---|---|---|
| `db` | The statements in `queries.sql`, run against the database in `POSTGRES_URL` | The team database is reachable |
| `snapshot` | Results saved from the database by `tools/snapshot.py` | The demo has to work with no connection |
| `sample` | Results saved from a database built with the three scripts in `database/` | There is no database yet |

Left unset, the mode is `db` when `POSTGRES_URL` is set, then `snapshot` if one has been saved, then `sample`.

## Connect the team database

1. Put the Neon connection string in `.env.local` as `POSTGRES_URL=...`. That is the file and the name `db.py` already reads, and `.gitignore` keeps it out of git. `.env.example` lists the other settings.
2. Run `python tools/check_queries.py`. It runs every read statement in `queries.sql` once with real values, inside a transaction that is rolled back, and prints `ok` or the PostgreSQL error for each.
3. Open http://127.0.0.1:5000/data. It shows the row count of all 16 tables and says if the two helper functions are missing.

R1, R2, P1, P2 and P6 call `services_on()` or `current_feeds()`, the first two statements in `queries.sql`. So do the stop search on R3 and the trip list on R5. If the database doesn't have the two functions, those screens show the PostgreSQL error. To create them, run:

```
python tools/check_queries.py --install-functions
```

To build a new database from nothing, run `database/schema.sql`, then `database/seed_GTFS.sql`, then `database/seeds.sql`, then the command above.

`/test-db` still works as before and still goes through `db.py`.

## How a screen runs its SQL

`queries.sql` names each statement in a comment and writes user values as `:name`:

```sql
-- name: r1_next_departures
-- Purpose (R1): Next three departures at each saved stop ...
WITH days (service_date, shift) AS (
    VALUES (CAST(:travel_date AS date), 0),
    ...
```

A screen asks for a statement by that name and passes the values:

```python
found = ask("r1_next_departures", travel_date=now.today, user_id=me()["id"], after_time=now.time_text)
```

`headway/sqlfile.py` finds the statement and turns each `:name` into the form psycopg takes. It changes nothing else, and values are always sent as parameters, never pasted into the SQL. User IDs come from the signed-in session, as the note at the top of `queries.sql` asks.

| ID | Screen | Statement in `queries.sql` | Template | Address |
|---|---|---|---|---|
| R1 | Next departures | `r1_next_departures` | `rider/departures.html` | `/rider/departures` |
| R2 | Commute check | `r2_commute_trips` | `rider/commute.html` | `/rider/commute` |
| R3 | Transfers nearby | `r3_cross_agency_transfers` | `rider/transfers.html` | `/rider/transfers` |
| R4 | Service alerts | `r4_my_active_alerts` | `rider/alerts.html` | `/rider/alerts` |
| R5 | Delay reports | `create_delay_report`, `r5_monthly_route_delays` | `rider/delays.html` | `/rider/delays` |
| P1 | Transfer hubs | `p1_transfer_hubs` | `planner/hubs.html` | `/planner/hubs` |
| P2 | Trips per hour | `p2_trips_per_hour` | `planner/frequency.html` | `/planner/frequency` |
| P3 | Service span | `p3_service_span` | `planner/span.html` | `/planner/span` |
| P4 | Weekend gaps | `p4_weekday_only_stops` | `planner/gaps.html` | `/planner/weekend-gaps` |
| P5 | Peak delays | `p5_peak_delay_ranking` | `planner/reliability.html` | `/planner/reliability` |
| P6 | Service change | `p6_compare_feeds` | `planner/changes.html` | `/planner/service-change` |

The pages also run ten of the simple statements for pickers and lists: `list_feeds`, `routes_by_agency`, `route_count_by_agency`, `users_by_role`, `find_user_by_email`, `my_saved_stops`, `my_commutes`, `search_stops`, `trip_timetable` and `my_delay_reports`. The Data page lists every statement in the file and the screen that runs it.

`create_delay_report` is the only write the app runs. The other write statements, `calendar_exceptions_on_date` and `list_alerts` have no screen yet.

`headway/support.sql` holds five lookups the screens need that `queries.sql` doesn't have, such as the account list on the sign-in page. It uses the same layout.

## Change a query

1. Edit the statement in `queries.sql`. A local server rereads the file when it changes, so reload the page.
2. Keep the `-- name:` line and the `:name` values. A new value also has to be passed in the `ask()` call in `app.py`.
3. Keep the result column names, since the pages read columns by name. If one goes missing, the screen says which.
4. Run `python tools/check_queries.py`, then `python -m pytest`.

If a statement fails while the app is running, its screen shows the PostgreSQL error where the results would be, and the rest of the page still loads.

The saved copy in `data/sample/` doesn't follow an edit by itself. The Data page says when the SQL is newer than the saved results, and one test fails until they are saved again from the database in `POSTGRES_URL`:

```
python tools/snapshot.py --out sample --at 2026-12-15T06:20
```

## The clock

Every schedule query takes its date and time from the app's clock, in Pacific time, so "today" means the same thing on a laptop and on a Vercel server.

To read schedules as of a fixed time, set `HEADWAY_NOW=2026-12-15T07:10` in `.env.local` or on Vercel. The Data page can also fix the clock for one browser.

R4 is the exception. `r4_my_active_alerts` uses the database's own `now()`, so alerts don't follow the app's clock.

## Save results for an offline demo

To save every screen's results from the database and replay them later, run:

```
python tools/snapshot.py --at 2026-12-15T07:10
```

The tool signs in as each account on the sign-in page, opens every page those accounts can reach and writes the rows to `data/snapshot/recording.json`. With `HEADWAY_DATA=snapshot` the app replays that file with its clock fixed at the snapshot time, and it never opens a database connection.

Password hashes are left out of the file, and nothing is written to the database. A delay report sent in `snapshot` or `sample` mode isn't stored, and the form says so.

## Put it on Vercel

Vercel finds the Flask instance named `app` in `app.py` and serves the files under `public/` from its CDN, so the repo needs no `vercel.json`. Vercel's Flask page has the details: https://vercel.com/docs/frameworks/backend/flask

1. Make sure the project has `POSTGRES_URL`. The Neon integration sets it.
2. Set `SECRET_KEY` to a long random string.
3. Redeploy. A changed environment variable applies only to deployments made after the change.

Neon's free plan suspends an idle database after five minutes, and the first query after that waits a moment for it to start. Open the site a minute before a demo.

## Settings

| Variable | What it does | Left unset |
|---|---|---|
| `POSTGRES_URL` | PostgreSQL connection string. `DATABASE_URL` is read if this one is missing | No database |
| `HEADWAY_DATA` | `db`, `snapshot` or `sample` | Chosen as described above |
| `HEADWAY_NOW` | A fixed Pacific time for schedule queries, such as `2026-12-15T07:10` | The current time |
| `SECRET_KEY` | Signs the session cookie | Derived from `POSTGRES_URL`, or from the app's location with no database |
| `HEADWAY_REQUIRE_PASSWORD` | `1` makes sign-in check a password | One-click sign-in |

## Sign-in

The sign-in page lists three accounts of each role and signs in with one click. The role in `app_user.role` picks the menu: `user` opens the rider menu, `planner` the planner menu, and `admin` both.

There is no password step by default, because the seed accounts have placeholder hashes (`TEST_ONLY_NO_LOGIN_n`). With `HEADWAY_REQUIRE_PASSWORD=1` the page asks for an email and a password and checks them against `app_user.password_hash` with Werkzeug's `check_password_hash`, so the hashes would have to come from `generate_password_hash`.

On a public address, one-click sign-in means anyone can sign in as a test rider and send delay reports, and in `db` mode each report is a real INSERT. To close that, deploy the public site with `HEADWAY_DATA=snapshot`.

## What the seed data shows

The seed data is generated, and a few screens look the way they do because of it:

| Screen | What you see | Why |
|---|---|---|
| R1 | Little or nothing after 5 PM | The last weekday trips start at 5:00 PM. Set the clock to a morning time |
| R3 | A transfer for Test User 3, none for Test User 1 or 2 | 116 of the 180 riders have a saved stop near another agency's stop |
| R4 | No alerts a week after seeding | `seeds.sql` dates each alert from one day before it ran to seven days after |
| P4 | Zero for every agency | Every stop has Saturday or Sunday service |
| P6 | Every route unchanged | One feed is loaded, so there is no second version to compare |

Running `seeds.sql` again doesn't renew the alerts, because it skips an alert whose headline already exists. This does:

```sql
UPDATE service_alert
SET starts_at = now() - INTERVAL '1 day', ends_at = now() + INTERVAL '7 days'
WHERE headline LIKE 'Synthetic alert #%';
```

The delay reports are generated too. P5 and R5 show that the queries work, and they say nothing about how reliable a real service is.

## Tests

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests run on the saved data and need no database. They open every screen with the right account, keep riders and planners apart and send delay reports through the form. They fail each statement in turn, and drop a column from each, to check that the page still opens and says what went wrong. They also check that every `ask()` call in `app.py` names a statement that exists and passes each value it takes.

## Design

Colors, type and shapes follow the Iteration 1.5 deck: navy title surfaces, amber accents, mist cards, navy table headers and transit lines with white stations. Cambria and Calibri are used where the machine has them. Caladea and Carlito load in their place otherwise.

## Credits

- Icons are from Font Awesome Free 7.3.1, licensed CC BY 4.0 (https://fontawesome.com).
- Carlito and Caladea are licensed under the SIL Open Font License 1.1. The license texts are in `public/static/fonts/`.

## AI use

The web app was generated with Claude (Anthropic, model Claude Fable 5.2) on Dec 14 and 15, 2026, from the team's proposal, the Iteration 1.5 deck and this repo's schema, seed scripts and `queries.sql`. That covers `app.py`, `headway/`, `templates/`, the CSS and script in `public/static/`, `tools/`, `tests/` and this README.

`queries.sql`, `db.py` and the files in `database/` came from the team and are unchanged. The results in `data/sample/` were recorded by `tools/snapshot.py` from a database built with those files.

The course syllabus allows AI use only with attribution, so the report needs an in-text citation and a reference-list entry for it. In APA style the entry reads: Anthropic. (2026). *Claude Fable 5.2* [Large language model]. https://claude.ai
