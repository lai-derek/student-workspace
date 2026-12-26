"""Reusable facts are entered once, filled locally, kept per application when asked (F2)."""

from __future__ import annotations

import pytest

from student_workspace import reusable_facts
from student_workspace.context import PROFILE
from student_workspace.state import WorkspaceStateError
from student_workspace.workspace import initialize_workspace


@pytest.fixture
def root(tmp_path):
    workspace = tmp_path / "workspace"
    initialize_workspace(workspace)
    return workspace


def text(field_id, label, **extra):
    return {"id": field_id, "label": label, "kind": "text", "options": [], **extra}


def form():
    return {
        "answers": {},
        "fields": [
            text("q1", "First name *"),
            text("q2", "Last name"),
            text("q3", "City"),
            text("q4", "Preferred work location"),
            text("q5", "LinkedIn profile URL"),
            text("q6", "Home address", private="home_address"),
            text("q7", "Country of residence", options=[{"value": "US", "label": "United States"}]),
        ],
    }


def test_facts_from_one_application_fill_the_next_and_a_local_override_stays_local(root):
    for key, value in {
        "given_name": "Ada",
        "family_name": "Example",
        "current_city": "Thousand Example",
        "current_country": "United States",
    }.items():
        result = reusable_facts.remember(root, key, value, application_id="app_a")
        assert result["status"] == "saved" and result["undo"]

    # After a restart the next application is filled from the saved facts.
    b = form()
    filled = reusable_facts.prefill(b, reusable_facts.lookup(root))
    assert b["answers"] == {
        "q1": "Ada",
        "q2": "Example",
        "q3": "Thousand Example",
        "q7": "United States",
    }
    assert set(filled) == {"q1", "q2", "q3", "q7"}
    # A preference is not the current location, and protected details stay with their own store.
    assert "q4" not in b["answers"] and "q6" not in b["answers"]

    # B overrides the city for that application only.
    kept = reusable_facts.remember(
        root, "current_city", "Example Harbor", application_id="app_b", scope="application"
    )
    assert kept["status"] == "kept_local"
    c = form()
    reusable_facts.prefill(c, reusable_facts.lookup(root))
    assert c["answers"]["q3"] == "Thousand Example"


def test_a_different_value_asks_before_changing_profile(root):
    reusable_facts.remember(root, "current_city", "Thousand Example", application_id="app_a")
    asked = reusable_facts.remember(root, "current_city", "Example Harbor", application_id="app_b")
    assert asked == {
        "status": "conflict",
        "key": "current_city",
        "profile_value": "Thousand Example",
        "application_value": "Example Harbor",
    }
    assert reusable_facts.lookup(root)["current_city"] == "Thousand Example"
    replaced = reusable_facts.remember(
        root, "current_city", "Example Harbor", application_id="app_b", replace=True
    )
    assert replaced["status"] == "saved" and replaced["previous"] == "Thousand Example"


def test_undo_restores_the_earlier_value_but_never_a_later_edit(root):
    reusable_facts.correct(root, "current_city", "Thousand Example")
    saved = reusable_facts.remember(
        root, "current_city", "Example Harbor", application_id="app_b", replace=True
    )
    reusable_facts.undo(root, "current_city", saved["undo"])
    assert reusable_facts.lookup(root)["current_city"] == "Thousand Example"

    again = reusable_facts.remember(
        root, "current_city", "Example Harbor", application_id="app_b", replace=True
    )
    reusable_facts.correct(root, "current_city", "Newer Example")
    with pytest.raises(WorkspaceStateError, match="changed again"):
        reusable_facts.undo(root, "current_city", again["undo"])
    assert reusable_facts.lookup(root)["current_city"] == "Newer Example"


def test_imports_are_idempotent_and_never_override_the_student(root):
    assert reusable_facts.import_facts(root, {"given_name": "Ada", "family_name": "Example"})["changed"] == [
        "given_name",
        "family_name",
    ]
    assert reusable_facts.import_facts(root, {"given_name": "Ada", "family_name": "Example"})["changed"] == []
    reusable_facts.correct(root, "family_name", "Example-Corrected")
    reusable_facts.import_facts(root, {"family_name": "Example"})
    assert reusable_facts.lookup(root)["family_name"] == "Example-Corrected"


def test_a_full_name_is_never_split(root):
    # Only explicit keys are imported: an ambiguous "name" stays unknown.
    assert reusable_facts.import_facts(root, {"name": "Mary Ann van Example"})["changed"] == []
    package = {"answers": {}, "fields": [text("q1", "First name"), text("q2", "Last name")]}
    assert reusable_facts.prefill(package, reusable_facts.lookup(root)) == []


def test_profile_links_are_reused_and_labels_match_equivalents(root):
    (root / PROFILE).write_text(
        "Portfolio: https://example.org/ada\nhttps://github.com/example\n", encoding="utf-8"
    )
    facts = reusable_facts.lookup(root)
    assert facts == {
        "github": "https://github.com/example",
        "portfolio": "https://example.org/ada",
        "portfolio_or_github": "https://example.org/ada",
    }
    assert reusable_facts.match_label("Given name") == "given_name"
    assert reusable_facts.match_label("Surname:") == "family_name"
    assert reusable_facts.match_label("GitHub URL") == "github"
    assert reusable_facts.match_label("Emergency contact last name") is None
    assert reusable_facts.match_label("City you would like to work in") is None
    assert reusable_facts.match_label("Willing to relocate?") is None


def test_answered_attested_and_ambiguous_choice_fields_are_left_alone(root):
    reusable_facts.correct(root, "current_country", "United States")
    package = {
        "answers": {"q1": "Typed by the student"},
        "fields": [
            text("q1", "Country"),
            text("q2", "Country", attestation=True),
            text(
                "q3",
                "Country of residence",
                options=[{"value": "1", "label": "United States"}, {"value": "2", "label": "United States"}],
            ),
        ],
    }
    assert reusable_facts.prefill(package, reusable_facts.lookup(root)) == []
    assert package["answers"] == {"q1": "Typed by the student"}


@pytest.mark.parametrize(
    "label, key",
    [("Location (City)*", "current_city"), ("Location", None), ("Preferred location (city)", None)],
)
def test_a_city_question_is_matched_only_when_it_plainly_asks_where_you_live(label, key):
    assert reusable_facts.match_label(label) == key


@pytest.mark.parametrize("given, expected", [("Ada", "Ada Example"), ("Ada Example", "Ada Example")])
def test_a_full_name_question_is_answered_from_the_saved_names(root, given, expected):
    reusable_facts.correct(root, "given_name", given)
    reusable_facts.correct(root, "family_name", "Example")
    package = {"answers": {}, "fields": [text("q1", "Full name *"), text("q2", "Emergency contact name")]}
    package["fields"].append(text("q3", "First name"))
    assert reusable_facts.prefill(package, reusable_facts.lookup(root)) == ["q1", "q3"]
    assert package["answers"] == {"q1": expected, "q3": "Ada"}
    earlier = {"answers": {"q3": "Ada Example"}, "fields": [text("q3", "First name")]}
    assert reusable_facts.prefill(earlier, reusable_facts.lookup(root)) == ["q3"]
    assert earlier["answers"] == {"q3": "Ada"}
