"""The finder routes behind the app's request checks, with synthetic data only."""

import time

from opportunity_discovery import web_search
from tests.section import Section
from tests.test_review import make_workspace

FILTERS = {"location": "Los Angeles", "interests": ["analog"], "kinds": ["role", "company"]}


def _wait(app, run_id):
    for _ in range(100):
        current = app.get(f"/finder/runs/{run_id}")
        if current["status"] != "running":
            return current
        time.sleep(0.05)
    raise AssertionError("the run didn't finish")


def test_interpret_start_poll_and_repeat(tmp_path, monkeypatch):
    monkeypatch.delenv(web_search.ENV_KEY, raising=False)
    root = make_workspace(tmp_path)
    app = Section(root)
    read = app.post("/finder/interpret", {"text": "Find analog companies near Los Angeles this summer"})
    # No per-run preflight: the request reads into fields, and web search settings come along.
    assert read["filters"]["location"] == "Los Angeles" and "estimate" not in read
    assert read["settings"]["external_search"] is True and read["settings"]["configured"] is False
    body = {"filters": FILTERS, "mode": "local", "client_key": "click-1"}
    run = app.post("/finder/runs", body)
    # The run stays open while the review runs, then finishes with a result.
    assert run["status"] == "running"
    assert app.post("/finder/runs", body)["id"] == run["id"]  # a repeated click starts nothing new
    done = _wait(app, run["id"])
    assert done["status"] == "done" and done["review"]["mode"] == "no-ai"
    assert any(step["text"].startswith("Searched what's collected") for step in done["progress"])
    app.get("/finder/runs/find_nothing", status=400)
    # With a key but web search turned off, Find still finishes and says why the web wasn't searched.
    monkeypatch.setenv(web_search.ENV_KEY, "test-key-not-real")
    assert app.post("/finder/settings", {"external_search": False})["external_search"] is False
    combined = _wait(app, app.post("/finder/runs", {"filters": FILTERS})["id"])
    assert combined["mode"] == "local" and "web" not in combined["sources"]
    assert app.get("/finder/settings")["key_source"] == "environment"
    monkeypatch.delenv(web_search.ENV_KEY, raising=False)
    assert app.get("/finder/settings")["configured"] is False
    assert app.get(f"/finder/runs/{run['id']}/applications") == {"links": {}}
    assert app.get("/finder/saved") == [] and app.get("/finder/projects") == []
    app.post("/finder/dismiss", {"id": "../x"}, status=400)
