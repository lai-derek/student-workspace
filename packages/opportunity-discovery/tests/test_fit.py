"""Private screening explanations for search results (D3), synthetic data only."""

from opportunity_discovery import finder
from opportunity_discovery.finder import Filters
from opportunity_discovery.fit import explain, requirements
from tests.test_finder import PROFILE, corpus

OSCILLATOR = {
    "id": "ent_osc",
    "title": "Synthetic oscillator board",
    "text": "Built an analog oscillator and prototyping rig with circuits coursework.",
}
FILTERS = Filters(location="Los Angeles", term="summer 2027", interests=["analog"], kinds=["role", "company"])


def results() -> list[dict]:
    return finder.local_search(FILTERS, corpus())["results"]


def by_employer(name: str) -> dict:
    return next(result for result in results() if result["employer"] == name)


def test_requirements_keep_mandatory_and_preferred_apart():
    lines = requirements("Required: coursework in circuits.\nPreferred: experience with power supply design.")
    assert [line["mandatory"] for line in lines] == [True, False]


def test_profile_change_changes_the_explanation_on_identical_results():
    role = by_employer("Example Circuits")
    without = explain(role, FILTERS, PROFILE, [])
    with_project = explain(role, FILTERS, PROFILE, [OSCILLATOR])
    circuits = "Required: coursework in circuits and hands-on prototyping."
    assert circuits in without["missing"]
    assert circuits in with_project["supported"]
    cited = next(item for item in with_project["items"] if item["requirement"] == circuits)
    assert cited["profile_evidence"]["id"] == "ent_osc"
    # The power-supply skill is preferred: it stays a gap, never a disqualification.
    assert with_project["gap"] == "Preferred: experience with power supply design."
    assert with_project["hard_conflicts"] == []
    assert "%" not in with_project["summary"]
    ranked = finder.rank(
        [
            {**role, "fit": without},
            {
                **by_employer("Sample Instruments"),
                "fit": explain(by_employer("Sample Instruments"), FILTERS, PROFILE, [OSCILLATOR]),
            },
        ]
    )
    assert ranked[0]["employer"] in {"Example Circuits", "Sample Instruments"}


def test_missing_requirements_stay_unknown_and_hard_conflicts_stay_visible():
    data = corpus()
    unknown_role = finder.role_result(data.roles[2], origin="collected")  # no requirements stated
    fit = explain(unknown_role, FILTERS, PROFILE, [])
    assert "Requirements" in fit["unknown"]
    far = finder.role_result(data.roles[4], origin="collected")  # Boston
    fit = explain(far, FILTERS, PROFILE, [])
    assert fit["hard_conflicts"] == ["Near Los Angeles"]
    graduate = {
        **finder.role_result(data.roles[1], origin="collected"),
        "requirements_text": "Must be pursuing a PhD.",
    }
    ranked = finder.rank([{**far, "fit": fit}, {**graduate, "fit": explain(graduate, FILTERS, PROFILE, [])}])
    assert ranked[-1]["employer"] == "Faraway Devices"


def test_company_results_describe_relevance_not_eligibility():
    company = by_employer("Quiet Oscillator Works")
    fit = explain(company, FILTERS, PROFILE, [OSCILLATOR])
    kinds = {item["kind"] for item in fit["items"]}
    assert kinds <= {"constraint", "relevance"}
    assert "not whether you qualify" in fit["summary"]
    opening = next(item for item in fit["items"] if item["requirement"] == "Open roles")
    assert opening["posting_evidence"] == "No opening found in checked sources."


def test_each_result_answers_the_five_questions():
    role = by_employer("Example Circuits")
    answers = explain(role, FILTERS, PROFILE, [OSCILLATOR])["answers"]
    reasons = " ".join(row["reason"] for row in answers["why"])
    assert "Matches your search" in reasons and "Found through" in reasons
    assert any(
        row["requirement"].startswith("Required: coursework in circuits") for row in answers["matches"]
    )
    assert answers["matches"][0]["from"]["id"] == "ent_osc"
    assert answers["disqualifiers"]["confirmed"] == []
    assert (
        answers["verified"]["last_success"] == role["observed_at"]
        and not answers["verified"]["reference_only"]
    )
    assert answers["verified"]["statement"].startswith(("Listed by", "Seen on"))
    # A failed later check keeps the last good date and says so.
    stale = {**role, "stale_since": "2026-12-19T00:00:00Z", "last_success": "2026-12-10T00:00:00Z"}
    verified = explain(stale, FILTERS, PROFILE, [])["answers"]["verified"]
    assert verified["last_success"].startswith("2026-12-10") and verified["failed_since"].startswith(
        "2026-12-19"
    )
    assert "later check failed on 2026-12-19" in verified["statement"]
    # Confirmed conflicts and uncertain requirements are told apart.
    far = finder.role_result(corpus().roles[4], origin="collected")
    disqualifiers = explain(far, FILTERS, PROFILE, [])["answers"]["disqualifiers"]
    assert [row["requirement"] for row in disqualifiers["confirmed"]] == ["Near Los Angeles"]
    assert all(row["why"] for row in disqualifiers["uncertain"])
    # What no source said stays visible.
    unknown_role = finder.role_result(corpus().roles[2], origin="collected")
    assert "Requirements" in explain(unknown_role, FILTERS, PROFILE, [])["answers"]["unknown"]


def test_a_saved_reference_is_never_called_verified():
    role = {**by_employer("Example Circuits"), "origin": "added", "opening": "unknown"}
    verified = explain(role, FILTERS, PROFILE, [])["answers"]["verified"]
    assert verified["reference_only"] and "doesn't confirm that the opening exists" in verified["statement"]
