"""Search intent and local results (D1), with a synthetic corpus only."""

import json
from datetime import date
from pathlib import Path

import pytest
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import finder
from opportunity_discovery.finder import Corpus, Filters, SearchRequest
from tests.test_review import make_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "finder"
PROFILE = {
    "schema_version": "1.0",
    "location_regions": [
        {"label": "San Diego", "match_terms": ["San Diego"], "context_terms": ["CA"]},
    ],
    "interest_keywords": ["analog", "oscillator"],
}
REQUEST = (
    "Find me a hands-on engineering role near Los Angeles this summer. Look for smaller companies "
    "doing work related to my interests, even if they don't have an internship posted."
)


def corpus() -> Corpus:
    data = json.loads((FIXTURES / "corpus.json").read_text(encoding="utf-8"))
    return Corpus(roles=data["roles"], companies=data["companies"])


def test_interpretation_is_editable_and_labels_its_sources():
    read = finder.interpret(REQUEST, PROFILE, date(2026, 12, 19))
    filters = read["filters"]
    # The place the student named wins over the profile's region, and is labeled as theirs.
    assert filters["location"] == "Los Angeles" and read["origins"]["location"] == "request"
    assert filters["term"] == "summer 2027" and "Summer 2027" in read["notes"][0]
    assert filters["interests"] == ["analog", "oscillator"] and read["origins"]["interests"] == "profile"
    assert filters["kinds"] == ["role", "company"]
    assert filters["hands_on"] and filters["smaller_companies"] and filters["category"] == "engineering"
    assert read["question"] is None
    # Without a named place the profile's chosen region is used and said; a home town is never assumed.
    fallback = finder.interpret("Find analog internships", PROFILE, date(2026, 12, 19))
    assert fallback["filters"]["location"] == "San Diego" and fallback["origins"]["location"] == "profile"
    # What the work is about is read from the request's own words.
    assert fallback["filters"]["interests"] == ["analog"] and fallback["question"] is None
    several = finder.interpret("Robotics or audio testing roles near Irvine", PROFILE, date(2026, 12, 19))
    assert several["filters"]["interests"] == ["robotics", "audio testing"]
    vague = finder.interpret("an internship near Irvine", PROFILE, date(2026, 12, 19))
    assert vague["filters"]["interests"] == [] and "What kind of work" in vague["question"]
    unknown = finder.interpret("Find analog internships", {"schema_version": "1.0"}, date(2026, 12, 19))
    assert unknown["filters"]["location"] is None and "Where should I look" in unknown["question"]


def test_relative_terms_resolve_visibly():
    assert finder.resolve_term("this summer", date(2026, 3, 1)) == (
        "summer 2026",
        '"this summer" read as Summer 2026.',
    )
    assert finder.resolve_term("this summer", date(2026, 12, 19))[0] == "summer 2027"
    assert finder.resolve_term("summer 2028", date(2026, 12, 19)) == ("summer 2028", None)
    assert finder.resolve_term("next fall", date(2026, 1, 5))[0] == "fall 2027"


def test_local_search_covers_the_synthetic_corpus(tmp_path):
    root = make_workspace(tmp_path)
    filters = Filters(**finder.interpret(REQUEST, PROFILE, date(2026, 12, 19))["filters"])
    run = finder.run_local(
        root, SearchRequest(text=REQUEST, filters=filters), corpus=corpus(), profile=PROFILE
    )
    roles = [result for result in run["results"] if result["kind"] == "role"]
    companies = [result for result in run["results"] if result["kind"] == "company"]
    # Two matching roles; the duplicate, the closed listing, Boston and marketing are left out.
    assert {role["employer"] for role in roles} == {"Example Circuits", "Sample Instruments"}
    assert run["duplicates"] == 1
    assert run["excluded"] == {"closed": 1, "outside the location": 1, "no match for the interests": 1}
    first = next(role for role in roles if role["employer"] == "Example Circuits")
    assert first["pay"] == {"text": "$32 per hour", "unit": "hour"}
    assert first["deadline"] == "2027-02-15" and first["term"] == "summer-2027"
    assert first["source_url"] == "https://board.example.invalid/jobs/101"
    assert first["observed_at"] == "2026-12-15T10:00:00Z"
    # A company without a posting is a separate kind of result, and its size stays unknown.
    (company,) = companies
    assert company["opening"] == "no-opening-found" and company["evidence"]["size"]["value"] == "unknown"
    assert company["id"] == finder.company_id("quiet-oscillator.invalid")
    # Nothing was created: no board item, Outreach company or application.
    assert not (root / ".student-workspace/opportunity-discovery/outreach.json").exists()
    assert finder.read_run(root, run["id"])["status"] == "done"


def test_explicit_location_overrides_the_profile(tmp_path):
    root = make_workspace(tmp_path)
    boston = Filters(location="Boston", interests=["analog"], kinds=["role"])
    run = finder.run_local(root, SearchRequest(filters=boston), corpus=corpus(), profile=PROFILE)
    assert [result["employer"] for result in run["results"]] == ["Faraway Devices"]


def test_empty_results_explain_what_was_searched(tmp_path):
    root = make_workspace(tmp_path)
    nothing = Filters(location="Seattle", interests=["photonics"], term="summer 2027")
    run = finder.run_local(root, SearchRequest(filters=nothing), corpus=corpus())
    assert run["results"] == []
    assert run["explanation"].startswith(
        "I searched 6 collected or added roles and 1 saved or surfaced companies"
    )
    assert "photonics, near Seattle, summer 2027" in run["explanation"]
    assert "outside the location" in run["explanation"]


def test_dismissals_persist_and_runs_cancel(tmp_path):
    root = make_workspace(tmp_path)
    finder.set_dismissed(root, "opp_1a1b2c3d4e5f60718293a4b5c6d7e8f9", True)
    filters = Filters(location="Los Angeles", interests=["analog"], kinds=["role"])
    run = finder.run_local(root, SearchRequest(filters=filters), corpus=corpus())
    assert [result["employer"] for result in run["results"]] == ["Example Circuits"]
    assert run["excluded"]["dismissed"] == 1
    with pytest.raises(WorkspaceStateError):
        finder.set_dismissed(root, "../escape", True)
    started = finder.new_run(root, SearchRequest(filters=filters, mode="combined"))
    finder.cancel(root, started["id"])
    assert finder.cancelled(started["id"])
    assert finder.read_run(root, started["id"])["cancel_requested"] is True
    with pytest.raises(WorkspaceStateError):
        finder.read_run(root, "find_../../x")


def test_workspace_corpus_reads_outreach_without_creating_records(tmp_path):
    from opportunity_discovery import outreach

    root = make_workspace(tmp_path)
    outreach.create_company(root, outreach.CompanyDetails(name="Sample Instruments", location="Los Angeles"))
    found = finder.workspace_corpus(root)
    assert found.roles == [] and [company["name"] for company in found.companies] == ["Sample Instruments"]
    run = finder.run_local(root, SearchRequest(filters=Filters(location="Los Angeles", kinds=["company"])))
    assert [result["employer"] for result in run["results"]] == ["Sample Instruments"]
    assert run["results"][0]["outreach_id"]
    assert len(outreach.load(root).companies) == 1


def test_assistant_tools_search_locally_and_read_a_shared_run(tmp_path):
    from student_workspace.agent import ToolContext
    from student_workspace.agent.privacy import clean_text

    from opportunity_discovery import agent

    root = make_workspace(tmp_path)
    marked = []
    context = ToolContext(root, {}, lambda: marked.append(True), lambda *_: {}, lambda *_: {}, clean_text)
    tools = {tool.name: tool for tool in agent.declare().tools}
    assert tools["find_roles_and_companies"].tier == "read"
    found = tools["find_roles_and_companies"].invoke(
        context,
        {"request": REQUEST, "location": "Boston", "term": None, "interests": ["analog"], "kinds": None},
    )
    # Fields the Assistant names count as set by hand.
    assert found["filters"]["location"] == "Boston" and found["filter_sources"]["location"] == "you"
    assert found["results"] == [] and "No roles are collected yet" in found["explanation"]
    started = finder.run_local(root, SearchRequest(filters=Filters(location="Los Angeles")), corpus=corpus())
    shared = tools["read_search_run"].invoke(context, {"run_id": started["id"]})
    assert shared["run_id"] == started["id"] and shared["results"]
    assert marked
    assert "opportunity_find" in {task.kind for task in agent.declare().tasks}


def test_an_empty_find_says_the_roles_are_not_collected_yet():
    assert "Check for new roles" in finder.explain_empty(Filters(kinds=("role",)), {"roles": 0}, {})
