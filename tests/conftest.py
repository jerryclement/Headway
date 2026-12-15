"""The tests run the app on the saved copy of the seed data in data/sample/. No database is needed."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Set before app.py is imported, so nothing in a local .env.local changes the run.
os.environ["HEADWAY_DATA"] = "sample"
os.environ["HEADWAY_REQUIRE_PASSWORD"] = "0"

import app as web  # noqa: E402
from headway import config  # noqa: E402
from headway.sources import open_recorded  # noqa: E402


@pytest.fixture()
def client():
    web.app.config.update(TESTING=True, HEADWAY_CSRF=False)
    with web.app.test_client() as test_client:
        yield test_client
    web.app.config.update(HEADWAY_CSRF=True, HEADWAY_SOURCE_FACTORY=None, HEADWAY_CLOCK=None)


@pytest.fixture(scope="session")
def accounts() -> dict[str, list[dict]]:
    """The accounts on the sign-in page, by role: 'user' (riders), 'planner' and 'admin'."""
    rows, _ = open_recorded("sample").run("demo_accounts", {"per_role": config.DEMO_ACCOUNTS_PER_ROLE})
    by_role: dict[str, list[dict]] = {}
    for row in rows:
        by_role.setdefault(row["role"], []).append(row)
    return by_role


@pytest.fixture()
def sign_in(client, accounts):
    def go(role: str, which: int = 0):
        return client.post("/sign-in", data={"email": accounts[role][which]["email"]})
    return go
