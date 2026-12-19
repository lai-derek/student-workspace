"""The finder routes behind the app's request checks, with synthetic data only."""

import time

from opportunity_discovery import web_search
from tests.section import Section
from tests.test_review import make_workspace

FILTERS = {"location": "Los Angeles", "interests": ["analog"], "kinds": ["role", "company"]}


def test_interpret_start_poll_and_repeat(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    app = Section(root)
    read = app.post("/finder/interpret", {"text": "Find analog companies near Los Angeles this summer"})
    assert read["filters"]["location"] == "Los Angeles" and read["estimate"]["price"] is None
    assert read["settings"]["external_search"] is False
    body = {"filters": FILTERS, "mode": "local", "client_key": "click-1"}
    run = app.post("/finder/runs", body)
    assert run["status"] == "done" and run["explanation"].startswith("I searched")
    assert app.post("/finder/runs", body)["id"] == run["id"]  # a repeated click starts nothing new
    assert app.get(f"/finder/runs/{run['id']}")["id"] == run["id"]
    app.get("/finder/runs/find_nothing", status=400)
    # Combined mode with web search off still finishes, and says why the web wasn't searched.
    combined = app.post("/finder/runs", {"filters": FILTERS, "mode": "combined"})
    for _ in range(50):
        current = app.get(f"/finder/runs/{combined['id']}")
        if current["status"] != "running":
            break
        time.sleep(0.05)
    assert current["sources"]["web"]["status"] == "off" and current["status"] == "done"
    assert app.post("/finder/settings", {"external_search": True})["external_search"] is True
    monkeypatch.delenv(web_search.ENV_KEY, raising=False)
    assert app.get("/finder/settings")["configured"] is False
    assert app.get("/finder/saved") == [] and app.get("/finder/projects") == []
    app.post("/finder/dismiss", {"id": "../x"}, status=400)
