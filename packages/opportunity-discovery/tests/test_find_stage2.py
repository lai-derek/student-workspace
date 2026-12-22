"""Find, Stage 2: two-pass review and companies worth emailing. A fake AI and synthetic roles."""

import pytest

from opportunity_discovery import find_review
from tests.test_find_flow import FILTERS, _candidate


def _roles(count, start=0):
    return [_candidate(f"opp_{start + index:016x}", opening="listed") for index in range(count)]


def _company(identifier, *, opening, nearby=True):
    return {
        "id": identifier,
        "kind": "company",
        "title": "Synthetic Small Labs",
        "employer": "Synthetic Small Labs",
        "opening": opening,
        "evidence": {
            "work": {"value": "Builds analog test fixtures."},
            "location": {"value": "Torrance, CA"},
        },
        "facts": {
            "role_type": "company",
            "fields": ["hardware"],
            "location": "Torrance, CA",
            "metro": "Los Angeles",
            "opening": opening,
            "nearby": nearby,
            "experience": [],
        },
    }


class TwoPass:
    """Skims and reviews from scripts, and records what each pass was sent."""

    def __init__(self, read=None, review=None, skim_fails=False):
        self.read = read or []
        self.answer = review or {"verdict": "Fine.", "matches": [], "also_consider": []}
        self.skim_fails = skim_fails
        self.skimmed: list[dict] = []
        self.reviewed: list[dict] = []

    def available(self):
        return True

    def skim(self, entries):
        self.skimmed.append(entries)
        if self.skim_fails:
            raise RuntimeError("timed out")
        return {"read": list(self.read)}, {"model": "fake-model", "input_tokens": 50, "output_tokens": 4}

    def review(self, evidence, feedback=None):
        self.reviewed.append(evidence)
        answer = self.answer(evidence) if callable(self.answer) else self.answer
        return answer, {"model": "fake-model", "input_tokens": 90, "output_tokens": 6}


def test_the_ai_skims_short_entries_then_reads_the_ones_it_chose():
    roles = _roles(80)
    chosen = [roles[index]["id"] for index in (55, 70, 3)]
    ai = TwoPass(read=[*chosen, "opp_" + "f" * 16, chosen[0]])
    result = find_review.review(roles, FILTERS, ai, {})
    (skimmed,) = ai.skimmed
    assert len(skimmed["entries"]) == 80 and skimmed["read"] == find_review.READ
    # The skim sees short entries only: no posting text, requirements or experience.
    assert skimmed["columns"] == list(find_review.SKIM_COLUMNS)
    assert all(len(row) == len(find_review.SKIM_COLUMNS) for row in skimmed["entries"])
    assert skimmed["entries"][0][:3] == [roles[0]["id"], "Analog Intern", "Synthetic"]
    (read,) = ai.reviewed
    sent = [row["result_id"] for row in read["candidates"]]
    # The chosen roles come first, in the skim's order; an id it wasn't shown and a repeat are
    # ignored; unused places go to the top of the order.
    assert sent[:3] == chosen and len(sent) == find_review.READ and len(set(sent)) == len(sent)
    assert sent[3] == roles[0]["id"]
    assert result["calls"] == 2 and result["tokens"] == {"input": 140, "output": 10}
    assert [step["pass"] for step in result["passes"]] == ["skim", "read"]
    assert result["passes"][0]["entries"] == 80 and result["passes"][0]["chosen"] == find_review.READ


def test_few_roles_are_read_without_a_skim():
    ai = TwoPass()
    result = find_review.review(_roles(find_review.READ), FILTERS, ai, {})
    assert ai.skimmed == [] and len(ai.reviewed[0]["candidates"]) == find_review.READ
    assert result["calls"] == 1


def test_a_failed_skim_falls_back_to_one_pass():
    ai = TwoPass(skim_fails=True)
    result = find_review.review(_roles(80), FILTERS, ai, {})
    assert len(ai.reviewed[0]["candidates"]) == find_review.POOL
    assert result["calls"] == 2 and result["passes"][0] == {"pass": "skim", "ok": False, "entries": 80}


def test_the_skim_sees_at_most_its_size():
    ai = TwoPass()
    find_review.review(_roles(find_review.SKIM + 100), FILTERS, ai, {})
    assert len(ai.skimmed[0]["entries"]) == find_review.SKIM


def test_a_reviewer_without_a_skim_keeps_one_pass():
    class OnePass(TwoPass):
        skim = None  # type: ignore[assignment]

    ai = OnePass()
    find_review.review(_roles(80), FILTERS, ai, {})
    assert len(ai.reviewed[0]["candidates"]) == find_review.POOL


# ---------- 5.3 companies worth emailing ----------


def test_companies_that_list_no_role_can_be_named_worth_emailing_never_as_openings():
    roles = _roles(3)
    quiet = _company("org_" + "1" * 16, opening="no-opening-found")
    unknown = _company("org_" + "2" * 16, opening="unknown", nearby=False)
    hiring = _company("org_" + "3" * 16, opening="verified-opening")
    closed = _company("org_" + "4" * 16, opening="closed")
    extra = [_company(f"org_{index:016x}", opening="unknown") for index in range(5, 9)]
    candidates = [*roles, hiring, closed, unknown, quiet, *extra]
    answer = {
        "verdict": "One small lab nearby lists nothing yet.",
        "matches": [{"result_id": roles[0]["id"], "why": "Fit.", "uses": []}],
        "also_consider": [],
        "companies_to_email": [
            {"result_id": quiet["id"], "why": "Small analog lab in Torrance; no role listed yet."},
            {"result_id": roles[1]["id"], "why": "A role is not a company to email."},
            {"result_id": hiring["id"], "why": "Lists a role already."},
            {"result_id": quiet["id"], "why": "Twice."},
            *({"result_id": company["id"], "why": "Also small."} for company in extra),
        ],
    }
    ai = TwoPass(review=answer)
    result = find_review.review(candidates, FILTERS, ai, {})
    offered = [row["result_id"] for row in ai.reviewed[0]["companies"]]
    # Only companies without a listed role reach the review, nearby ones first; never one that
    # lists a role or is closed.
    assert offered[0] == quiet["id"] and unknown["id"] in offered
    assert hiring["id"] not in offered and closed["id"] not in offered
    assert set(ai.reviewed[0]["companies"][0]) == {
        "result_id",
        "name",
        "location",
        "metro",
        "fields",
        "opening",
        "work_excerpt",
    }
    picked = [row["result_id"] for row in result["companies"]]
    assert picked[0] == quiet["id"] and len(picked) == find_review.EMAIL_PICKS
    assert roles[1]["id"] not in picked and hiring["id"] not in picked
    assert result["companies"][0]["why"].startswith("Small analog lab")
    assert any("companies_to_email" in line for line in result["dropped"])


def test_without_ai_no_company_is_named():
    result = find_review.without_ai([_company("org_" + "1" * 16, opening="unknown")], FILTERS, "disconnected")
    assert result["companies"] == []


@pytest.mark.parametrize("roles", [0, 1])
def test_a_role_is_never_a_company_to_email(roles):
    candidates = [*_roles(roles), _company("org_" + "1" * 16, opening="unknown")]
    assert all(result["kind"] == "company" for result in find_review.email_candidates(candidates))
