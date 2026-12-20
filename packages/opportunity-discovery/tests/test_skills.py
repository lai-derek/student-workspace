"""Skills in these results and skills to explore (W2 extension). Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from opportunity_discovery import finder, skills
from tests.section import register
from tests.test_review import make_workspace

LABELED = json.loads((Path(__file__).parent / "fixtures/skills/labeled.json").read_text("utf-8"))


def role(identifier, requirements="", **extra):
    return {
        "id": identifier,
        "kind": "role",
        "title": f"Role {identifier}",
        "employer": "Synthetic Co",
        "official_url": f"https://synthetic.invalid/jobs/{identifier}",
        "observed_at": "2026-12-15T10:00:00Z",
        "opening": "listed",
        "requirements_text": requirements,
        **extra,
    }


RESULTS = [
    role("opp_a", "Requirements:\nPython\nPCB design in Altium\nPreferred: SPICE simulation"),
    role("opp_b", "Qualifications:\nPython scripting\nPCB layout\nPreferred: Python 3"),
    role("opp_c", "Preferred: Python\nOscilloscopes\nNo PCB design experience needed"),
    role("opp_d", "Required: Verilog\nPython is a plus"),
    role("opp_a", "Requirements:\nPython"),  # the same role again
    role("opp_e", ""),  # no readable requirements
    role("opp_f", "Requirements:\nPython", opening="closed"),
    role("opp_g", "Requirements:\nPython", stale_since="2026-12-10T00:00:00Z"),
    {"id": "co_1", "kind": "company", "employer": "Prospect Co", "requirements_text": "Python"},
]


def test_extraction_matches_hand_labels():
    errors = []
    for example in LABELED["examples"]:
        found = {skill: info["level"] for skill, info in skills.skills_in(example["text"]).items()}
        if found != example["skills"]:
            errors.append((example["text"], found, example["skills"]))
    assert errors == [], errors


def test_counts_have_denominators_and_exclusions():
    summary = skills.in_results(RESULTS)
    assert summary["roles"] == 8 and summary["usable"] == 4
    assert summary["excluded"] == {
        "prospect": 1,
        "closed": 1,
        "stale": 1,
        "duplicate": 1,
        "no-requirements": 1,
    }
    by = {entry["skill"]: entry for entry in summary["skills"]}
    assert list(by)[:2] == ["Python", "PCB design"]
    # Once per role; required wins over preferred in the same role; negation never counts.
    assert (by["Python"]["roles"], by["Python"]["required"], by["Python"]["preferred"]) == (4, 2, 2)
    assert (by["PCB design"]["roles"], by["PCB design"]["required"]) == (2, 2)
    assert {source["role_id"] for source in by["PCB design"]["sources"]} == {"opp_a", "opp_b"}
    assert all(source["url"] and source["excerpt"] for source in by["Python"]["sources"])
    assert summary["scope"] == "These roles from this search only."


def test_too_few_roles_hides_the_ranking_and_says_why():
    summary = skills.in_results(RESULTS[:2])
    assert summary["skills"] == [] and "Only 2 of 2 roles" in summary["note"]
    filtered = skills.in_results([r for r in RESULTS if r.get("id") != "opp_d"])
    assert filtered["usable"] == 3  # changing the filter changes the denominator


def test_missing_profile_evidence_is_not_a_lack_of_experience():
    summary = skills.in_results(RESULTS, profile_support=lambda skill: None)
    assert all(entry["profile_evidence"] is None for entry in summary["skills"])


@pytest.fixture
def root(tmp_path, monkeypatch):
    path = make_workspace(tmp_path)
    register(path)

    def no_ai(*_args, **_kwargs):
        raise AssertionError("no AI call may be made for skills")

    monkeypatch.setattr("student_workspace.agent.runner.structured", no_ai)
    return path


def test_tracking_is_private_deduplicated_and_survives_expiry_and_removal(root):
    run = finder.new_run(root, finder.SearchRequest(filters=finder.Filters()))
    run["results"] = RESULTS
    finder.write_run(root, run)
    summary = skills.for_run(root, run["id"])
    python = next(entry for entry in summary["skills"] if entry["skill"] == "Python")
    first = skills.track(root, "Python", python["sources"][:1])
    again = skills.track(root, "Python", python["sources"][:2])  # tracked twice, one more role linked
    assert first["skill"] == again["skill"] == "Python"
    assert [source["role_id"] for source in again["sources"]] == ["opp_a", "opp_b"]
    # "Restart": the list is read back from the workspace, not memory.
    (saved,) = skills.tracked(root)
    assert saved["skill"] == "Python" and len(saved["sources"]) == 2
    # The posting expiring changes nothing in the list.
    run["results"] = [dict(RESULTS[0], opening="closed")]
    finder.write_run(root, run)
    assert skills.tracked(root)[0]["sources"][0]["role_id"] == "opp_a"
    # Tracking never touches the profile, ranking inputs or résumé.
    assert not (root / "profile").exists() or not any(
        "Python" in p.read_text("utf-8", "ignore") for p in (root / "profile").rglob("*.md")
    )
    assert skills.untrack(root, "Python") == []
    assert finder.read_run(root, run["id"])["results"]  # removing a skill keeps its roles
    with pytest.raises(Exception, match="Choose a skill"):
        skills.track(root, "Underwater basket weaving", [])
