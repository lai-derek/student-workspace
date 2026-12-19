"""The reproducible discovery exercise (D6), with a deterministic fake search and model.

Run it with `python -m pytest tests/test_finder_scenario.py -q -s` to print the observed
counts. They describe this synthetic data only and say nothing about real-world coverage.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from opportunity_discovery import finder, ideas, web_search
from opportunity_discovery.finder import Filters, SearchRequest
from opportunity_discovery.web_search import SearchStop
from tests.test_finder import corpus
from tests.test_review import make_workspace

SCENARIO = json.loads((Path(__file__).parent / "fixtures/finder/scenario.json").read_text("utf-8"))


class FakeSearch:
    """Answers from the scenario only. `broken` makes the contents service fail."""

    def __init__(self, contents: dict[str, str], *, broken: bool = False) -> None:
        self.contents = contents
        self.broken = broken
        self.calls = 0

    def __call__(self, url, headers, body, timeout):
        self.calls += 1
        if url == web_search.SEARCH_URL:
            entry = next((item for item in SCENARIO["search"] if item["match"] in body["query"]), None)
            results = [
                {
                    "url": hit["url"],
                    "title": hit["title"],
                    "text": hit["text"],
                    "extras": {"links": hit["links"]},
                }
                for hit in (entry["results"] if entry else [])
            ]
            return 200, {"results": results}
        if self.broken:
            raise SearchStop("timeout", "Synthetic contents timeout.")
        return 200, {
            "results": [{"url": u, "text": self.contents[u]} for u in body["urls"] if u in self.contents]
        }


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setenv(web_search.ENV_KEY, "synthetic-key-not-real")
    web_search.set_external_search(root, True)
    return root


def run(root, mode, transport, query="engineering"):
    spec = SCENARIO["queries"][query]
    read = finder.interpret(spec["text"], SCENARIO["profile"], date(2026, 12, 19))
    filters = Filters(**read["filters"])
    if "interests" in spec:
        filters = filters.model_copy(update={"interests": spec["interests"], "category": spec["category"]})
    request = SearchRequest(text=spec["text"], filters=filters, mode=mode)
    return web_search.run_search(
        root,
        request,
        corpus=corpus(),
        profile=SCENARIO["profile"],
        projects=SCENARIO["projects"],
        interpretation=read,
        transport=transport,
    )


def test_local_and_combined_runs_on_the_same_data(root):
    local = run(root, "local", FakeSearch(SCENARIO["contents"]))
    combined = run(root, "combined", FakeSearch(SCENARIO["contents"]))
    observed = {"local only": finder.metrics(local), "combined": finder.metrics(combined)}
    print(json.dumps(observed, indent=1))
    assert observed["local only"]["sources"]["web"]["status"] == "not used"
    assert observed["combined"]["sources"]["web"]["status"] == "ok"
    assert observed["combined"]["results"] > observed["local only"]["results"]
    assert observed["combined"]["beyond_boards"].endswith("relevant")
    assert observed["combined"]["unsupported_claims"] == 0
    assert observed["combined"]["duplicates_combined"] >= 1
    by_kind = {(r["kind"], r["employer"]): r for r in combined["results"]}
    # One company outside the boards with a verified role, and a prospect with a public contact only.
    assert by_kind[("company", "Bench Filter Co")]["opening"] == "verified-opening"
    assert by_kind[("role", "Bench Filter Co")]["title"] == "Analog Test Intern"
    garden = by_kind[("company", "Signal Garden")]
    assert (
        garden["opening"] == "no-opening-found"
        and garden["contact"]["email"] == "hello@signal-garden.invalid"
    )
    # The alternate request outside engineering uses the same path.
    museum = run(root, "combined", FakeSearch(SCENARIO["contents"]), query="outside_engineering")
    titles = {r.get("title") for r in museum["results"]}
    assert "Museum Education Intern" in titles
    print(json.dumps({"outside engineering": finder.metrics(museum)}, indent=1))


def test_second_run_keeps_decisions_and_recognizes_a_new_opening(root):
    first = run(root, "combined", FakeSearch(SCENARIO["contents"]))
    garden = next(r for r in first["results"] if r["employer"] == "Signal Garden")
    saved = ideas.save(
        root,
        garden,
        ideas.Idea(skill="Kit documentation", experiment="Write a build guide.", origin="manual"),
    )
    finder.set_dismissed(
        root, next(r["id"] for r in first["results"] if r["employer"] == "Sample Instruments"), True
    )
    contents = dict(SCENARIO["contents"])
    new = SCENARIO["new_opening"]
    contents[new["url"]] = contents[new["url"]].replace(
        "Analog Test Intern", "Analog Test Intern\n" + new["add"]
    )
    second = run(root, "combined", FakeSearch(contents))
    assert ideas.item(root, garden["id"])["revision"] == saved["item"]["revision"]
    assert "Sample Instruments" not in {r["employer"] for r in second["results"]}
    assert {r["title"] for r in second["results"] if r.get("new")} == {new["add"]}


def test_a_broken_source_shows_partial_evidence_never_a_closure(root):
    run(root, "combined", FakeSearch(SCENARIO["contents"]))
    broken = run(root, "combined", FakeSearch(SCENARIO["contents"], broken=True))
    assert broken["status"] == "partial"
    bench = next(
        r for r in broken["results"] if r["kind"] == "company" and r["employer"] == "Bench Filter Co"
    )
    assert bench["opening"] == "verified-opening"  # kept from the last successful read
    assert finder.public_facts(root)["companies"][bench["id"]]["stale_since"]
    assert any(r["employer"] == "Example Circuits" for r in broken["results"])
