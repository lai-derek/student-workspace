"""Find when it's interrupted, repeated or unattended. A fake AI and synthetic pages only."""

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest
from student_workspace.agent import runs
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import find_flow, find_follow_up, finder, saved_searches
from opportunity_discovery.finder import Corpus, Filters, SearchRequest
from tests.test_find_flow import PROFILE, PROJECTS, Reviewer, Web, find, root  # noqa: F401

NOTHING = {"matches": [], "also_consider": []}


def ai(available=True):
    return Reviewer([NOTHING], available=available)


def weekly(root, run):  # noqa: F811
    search = saved_searches.save(root, run["id"])
    saved_searches.update(root, search["id"], weekly=True)
    return search["id"]


def test_a_weekly_run_searches_even_when_a_place_was_never_given(root):  # noqa: F811
    request = SearchRequest(
        text="hardware internship", filters=Filters(interests=["hardware"], kinds=["role"]), mode="combined"
    )
    options = {"corpus": Corpus(), "profile": PROFILE, "projects": PROJECTS, "reviewer": ai(available=False)}
    attended = Web()
    asked = find_flow.run(root, request, transport=attended, **options)
    assert asked["status"] == "question" and attended.sent == []  # someone is there to answer
    identifier = weekly(root, asked)
    # As a week later: the question isn't a recent one any more.
    finder._file(root, "questions.json").write_text(json.dumps({"asked": []}), encoding="utf-8")
    alone = Web()
    ran = saved_searches.run_one(root, identifier, reviewer=ai(available=False), transport=alone)
    assert ran["status"] in {"done", "partial"} and alone.sent and ran["results"]
    assert "question" not in ran


def test_a_weekly_search_runs_once_when_two_processes_want_it(root):  # noqa: F811
    identifier = weekly(root, find(root, ai()))
    started, release = threading.Event(), threading.Event()

    class Slow(Web):
        def __call__(self, *args):
            started.set()
            release.wait(20)
            return super().__call__(*args)

    ran = []
    first = threading.Thread(
        target=lambda: ran.extend(saved_searches.run_due(root, reviewer=ai(), transport=Slow()))
    )
    first.start()
    assert started.wait(20)
    assert "weekly:" + identifier in runs.ACTIVE  # closing the app asks first
    other = Web()
    assert [row["id"] for row in saved_searches.due(root)] == [identifier]
    assert saved_searches.run_due(root, reviewer=ai(), transport=other) == [] and other.sent == []
    release.set()
    first.join(30)
    assert len(ran) == 1 and "weekly:" + identifier not in runs.ACTIVE
    # The other process listed it as due before the first finished: it checks again.
    assert (
        saved_searches.run_one(root, identifier, reviewer=ai(), transport=other, only_due=True) is None
        and other.sent == []
    )


def test_a_follow_up_the_app_closed_on_is_ended_and_another_can_be_asked(root):  # noqa: F811
    run = find(root, ai())
    find_follow_up.start(root, run["id"], "smaller companies")
    assert find_follow_up.recovered(root, run["id"])["status"] == "running"  # still being answered
    runs.ACTIVE.clear()  # the app was closed and opened again
    after = find_follow_up.recovered(root, run["id"])
    assert after["status"] == run["status"] and "follow_up_pending" not in after
    assert after["follow_ups"][-1]["text"] == "smaller companies"
    assert "app closed" in after["follow_ups"][-1]["reply"]
    assert after["review"] == run["review"] and after["results"] == run["results"]
    assert find_follow_up.start(root, run["id"], "and remote ones")["status"] == "running"
    runs.ACTIVE.clear()


def test_closing_in_the_middle_of_a_follow_up_search_keeps_the_results(root):  # noqa: F811
    class Asked(Reviewer):
        def follow_up(self, _conversation):
            return {"reply": "Searching.", "action": "search", "queries": ["analog internship Torrance"]}, {}

    run = find(root, ai())
    find_follow_up.start(root, run["id"], "more like these")

    class Closed(BaseException):
        pass

    def closing(*_args):
        raise Closed

    with pytest.raises(Closed):
        find_follow_up.follow_up(
            root, run["id"], "more like these", reviewer=Asked([NOTHING]), transport=closing, pending=True
        )
    assert finder.read_run(root, run["id"])["status"] == "running"
    runs.ACTIVE.clear()
    after = find_follow_up.recovered(root, run["id"])
    assert after["status"] == run["status"] and after["follow_ups"][-1]["text"] == "more like these"
    assert after["review"] == run["review"] and not after.get("rounds")


def test_cancel_never_reopens_a_search_that_just_finished(root, monkeypatch):  # noqa: F811
    run = finder.new_run(root, SearchRequest(filters=Filters()))
    real, wrote = finder.read_run, threading.Event()

    def finish():
        finder.write_run(root, {**run, "status": "done"})
        wrote.set()

    worker = threading.Thread(target=finish)

    def slow(*args):
        found = real(*args)
        worker.start()  # the search finishes just after Cancel read it
        wrote.wait(0.5)
        return found

    monkeypatch.setattr(finder, "read_run", slow)
    finder.cancel(root, run["id"])
    worker.join(10)
    monkeypatch.setattr(finder, "read_run", real)
    assert finder.read_run(root, run["id"])["status"] == "done"
    done = finder.new_run(root, SearchRequest(filters=Filters()))
    finder.write_run(root, {**done, "status": "done"})
    finder.cancel(root, done["id"])
    assert not finder.cancelled(done["id"])  # a later follow-up may still search


@pytest.mark.parametrize("record", [None, [], {}, {"id": "x", "text": None}, "whole"])
def test_a_damaged_saved_search_is_listed_and_the_others_still_run(root, record):  # noqa: F811
    identifier = weekly(root, find(root, ai()))
    path = saved_searches._path(root)
    data = json.loads(path.read_text(encoding="utf-8"))
    good = data["searches"][identifier]
    data["searches"]["saved_" + "0" * 16] = {**good, "created_at": "someday"} if record == "whole" else record
    path.write_text(json.dumps(data), encoding="utf-8")
    first, damaged = saved_searches.listed(root)
    assert first["id"] == identifier and damaged["damaged"] is True and damaged["weekly"] is False
    assert len(saved_searches.run_due(root, reviewer=ai(), transport=Web())) == 1
    with pytest.raises(WorkspaceStateError, match="can't be read"):
        saved_searches.update(root, damaged["id"], weekly=True)
    assert [row["id"] for row in saved_searches.remove(root, damaged["id"])] == [identifier]
    later = datetime.now(UTC) + timedelta(days=8)
    assert [row["id"] for row in saved_searches.due(root, later)] == [identifier]


def test_find_counts_as_work_in_progress(root, monkeypatch):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from opportunity_discovery import finder_web

    seen, done = [], threading.Event()

    def running(_root, _request, *, run, **_options):
        seen.append(run["id"] in runs.ACTIVE)
        done.set()

    monkeypatch.setattr(find_flow, "run", running)
    app = FastAPI()
    app.include_router(finder_web.router(root))
    response = TestClient(app).post("/finder/runs", json={"text": "hardware", "filters": {}})
    assert response.status_code == 200 and done.wait(10) and seen == [True]
