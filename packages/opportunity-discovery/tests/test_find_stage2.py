"""Find, Stage 2: two-pass review and companies worth emailing. A fake AI and synthetic roles."""

import pytest
from student_workspace.agent import runs

from opportunity_discovery import find_review
from tests.test_find_flow import FILTERS, _candidate


def _roles(count, start=0):
    return [
        _candidate(f"opp_{start + index:016x}", opening="listed") | {"title": f"Analog Intern {index}"}
        for index in range(count)
    ]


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
    assert skimmed["entries"][0][:3] == [roles[0]["id"], "Analog Intern 0", "Synthetic"]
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


def test_a_company_search_names_more_companies():
    small = [_company(f"org_{index:016x}", opening="unknown") for index in range(1, 13)]
    answer = {
        "verdict": "Start with the first two.",
        "matches": [],
        "also_consider": [],
        "companies_to_email": [{"result_id": company["id"], "why": "Small team."} for company in small],
    }
    ai = TwoPass(review=answer)
    result = find_review.review(small, FILTERS.model_copy(update={"kinds": ["company"]}), ai, {})
    assert len(ai.reviewed[0]["companies"]) == 12
    assert len(result["companies"]) == 8


def test_without_ai_the_closest_roles_show_when_nothing_agrees():
    def role(identifier, *disagrees, keyword=True):
        return {
            "id": identifier,
            "kind": "role",
            "matched": {"keyword": keyword},
            "disagrees": list(disagrees),
            "facts": {"experience": None},
        }

    found = [
        role("unstated", "role type not stated"),
        role("elsewhere", "outside the area"),
        role("senior", "needs more experience"),
        role("two", "outside the area", "another field"),
        role("unrelated", "outside the area", keyword=False),
    ]
    result = find_review.without_ai(found, FILTERS, "disconnected")
    assert result["matches"] == [] and "none agree" in result["verdict"]
    rows = result["fallback"]["matches"]
    assert [row["result_id"] for row in rows] == ["elsewhere", "unstated"]
    assert rows[0]["why"] == "Differs: outside the area."
    # A full match needs no stand-ins.
    assert find_review.without_ai([role("fits"), *found], FILTERS, "disconnected")["fallback"] is None


def test_without_ai_no_company_is_named():
    result = find_review.without_ai([_company("org_" + "1" * 16, opening="unknown")], FILTERS, "disconnected")
    assert result["companies"] == []


@pytest.mark.parametrize("roles", [0, 1])
def test_a_role_is_never_a_company_to_email(roles):
    candidates = [*_roles(roles), _company("org_" + "1" * 16, opening="unknown")]
    assert all(result["kind"] == "company" for result in find_review.email_candidates(candidates))


# ---------- 5.2 follow-up messages ----------

from opportunity_discovery import auto_evaluation, find_follow_up, finder  # noqa: E402
from tests import test_find_ai  # noqa: E402
from tests.test_find_ai import FakeAI  # noqa: E402
from tests.test_find_flow import Web, root  # noqa: E402, F401


def _pick_first(evidence):
    first = evidence["candidates"][0]["result_id"]
    return {
        "verdict": "One fits.",
        "matches": [{"result_id": first, "why": "Fit.", "uses": []}],
        "also_consider": [],
    }


class Conversing(FakeAI):
    def __init__(self, replies, **kwargs):
        super().__init__(reviews=[_pick_first], **kwargs)
        self.replies = replies
        self.followed: list[dict] = []

    def follow_up(self, conversation):
        self.followed.append(conversation)
        return self.replies[len(self.followed) - 1], {
            "model": "fake-model",
            "input_tokens": 5,
            "output_tokens": 2,
        }


def _day_count(root):  # noqa: F811
    days = auto_evaluation.find_reviews(root)["days"]
    return sum(days.values())


def test_a_follow_up_answered_from_the_results_changes_nothing_else(root):  # noqa: F811
    ai = Conversing([{"reply": "It's a small lab in Torrance.", "action": "answer", "queries": []}])
    run = test_find_ai.find(root, ai)
    before, counted = run["review"], _day_count(root)
    run = find_follow_up.follow_up(root, run["id"], "why not the second one?", reviewer=ai, transport=Web())
    (conversation,) = ai.followed
    assert conversation["follow_ups"] == ["why not the second one?"]
    assert conversation["shown"][0]["number"] == 1 and conversation["shown"][0]["why"] == "Fit."
    assert conversation["columns"] == list(find_review.SKIM_COLUMNS)
    assert run["follow_ups"][-1]["reply"] == "It's a small lab in Torrance."
    assert run["review"] == before and not run.get("rounds") and run["status"] in {"done", "partial"}
    assert _day_count(root) == counted + 1  # a follow-up counts once


def test_a_follow_up_can_choose_again_and_the_earlier_result_stays_reachable(root):  # noqa: F811
    ai = Conversing([{"reply": "Choosing smaller companies.", "action": "review", "queries": []}])
    run = test_find_ai.find(root, ai)
    first = run["review"]
    run = find_follow_up.follow_up(root, run["id"], "smaller companies", reviewer=ai, transport=Web())
    # What the student reads was written about the new picks, not promised before them.
    assert run["follow_ups"][-1]["reply"] == run["review"]["verdict"]
    assert ai.review_sent[-1]["follow_ups"] == ["smaller companies"]
    assert run["rounds"][0]["review"]["matches"] == first["matches"]
    assert find_follow_up.show_round(root, run["id"], 0)["label"] == run["request_text"]
    assert run["follow_ups"][-1]["round"] == 1 and run["review"]["mode"] == "ai"


def test_a_follow_up_can_search_more_within_the_limits_and_never_sends_private_details(root):  # noqa: F811
    web = Web()
    ai = Conversing(
        [
            {
                "reply": "Searching for more like it.",
                "action": "search",
                "queries": ["analog test labs Torrance internship", "Avery Example hardware internship"],
            }
        ]
    )
    run = test_find_ai.find(root, ai, web=web)
    sent_before = len(web.sent)
    run = find_follow_up.follow_up(root, run["id"], "more like the first one", reviewer=ai, transport=web)
    queries = [body["query"] for body in web.sent[sent_before:] if "query" in body]
    assert queries == ["analog test labs Torrance internship"]
    assert (
        run["follow_ups"][-1]["searches"]["sent"] == 1 and run["follow_ups"][-1]["searches"]["left_out"] == 1
    )
    assert len(run["rounds"]) == 1


def test_without_ai_a_follow_up_says_so_and_changes_nothing(root):  # noqa: F811
    run = test_find_ai.find(root, FakeAI())
    off = Conversing([], available=False)
    run = find_follow_up.follow_up(root, run["id"], "smaller companies", reviewer=off, transport=Web())
    assert (
        run["follow_ups"][-1]["action"] == "none" and "AI isn't connected" in run["follow_ups"][-1]["reply"]
    )
    assert off.followed == []


def test_one_follow_up_at_a_time(root):  # noqa: F811
    run = test_find_ai.find(root, FakeAI())
    find_follow_up.start(root, run["id"], "smaller companies")
    with pytest.raises(Exception, match="still being answered"):
        find_follow_up.start(root, run["id"], "and remote ones")
    assert finder.read_run(root, run["id"])["status"] == "running"
    runs.ACTIVE.discard(find_follow_up.key(run["id"]))


# ---------- 5.6 learning from choices ----------

from opportunity_discovery import choices  # noqa: E402


def test_the_choices_summary_guides_the_ai_and_can_be_read_corrected_and_cleared(root):  # noqa: F811
    ai = FakeAI()
    run = test_find_ai.find(root, ai)
    roles = [result for result in run["results"] if result["kind"] == "role"]
    assert choices.for_ai(root) is None  # too little history: nothing is sent
    assert "recent_choices" not in ai.review_sent[-1]
    finder.set_dismissed(root, roles[0]["id"], True, "too-senior")
    finder.set_dismissed(root, "opp_" + "d" * 16, True)
    current = choices.summary(root)
    assert current["choices"] == 2 and not current["enough"]
    finder.set_dismissed(root, "opp_" + "e" * 16, True, "too-far")
    current = choices.summary(root)
    assert current["enough"] and current["choices"] == 3
    assert f"Dismissed as too senior (1): {roles[0]['title']}" in current["text"]
    assert "Dismissed without a reason: 1." in current["text"]
    # It guides the next review, which is told it's never a filter.
    test_find_ai.find(root, ai)
    assert ai.review_sent[-1]["recent_choices"] == current["text"]
    # The student can put it in their own words, and clear it.
    corrected = choices.correct(root, "I prefer small hardware teams; senior roles are out.")
    assert (
        corrected["edited"] and choices.for_ai(root) == "I prefer small hardware teams; senior roles are out."
    )
    cleared = choices.clear(root)
    assert cleared["choices"] == 0 and not cleared["edited"] and choices.for_ai(root) is None
    # Choices after clearing count again.
    for index in range(3):
        finder.set_dismissed(root, f"opp_{index + 1:016x}", True, "wrong-field")
    assert choices.summary(root)["choices"] == 3


def test_the_choices_summary_never_holds_private_notes(root):  # noqa: F811
    from student_workspace.applications import start_application

    start_application(
        root, title="Hardware Intern at Synthetic Labs", note="My private note about the recruiter"
    )
    for index in range(2):
        finder.set_dismissed(root, f"opp_{index + 1:016x}", True, "too-old")
    text = choices.summary(root)["text"]
    assert "Applied or applying (1): Hardware Intern at Synthetic Labs" in text
    assert "private note" not in text


# ---------- 5.5 weekly saved searches ----------

from datetime import UTC, datetime, timedelta  # noqa: E402

from opportunity_discovery import ideas, saved_searches  # noqa: E402
from opportunity_discovery.finder import Corpus  # noqa: E402

COLLECTED = Corpus(
    roles=[
        {
            "opportunity_id": "opp_" + "7" * 16,
            "title": "Hardware Test Intern",
            "organization": "Synthetic Bench Co",
            "official_url": "https://synthetic-bench.invalid/jobs/7",
            "location_text": "Torrance, CA",
            "engagement_type": "internship",
            "requirements_text": "Oscilloscopes and soldering.",
        }
    ]
)


def test_a_saved_search_runs_weekly_only_when_turned_on_and_shows_only_new_roles(root, monkeypatch):  # noqa: F811
    ai = FakeAI()
    run = test_find_ai.find(root, ai)
    search = saved_searches.save(root, run["id"])
    assert search["weekly"] is False and search["max_web_calls"] == saved_searches.DEFAULT_WEB_CALLS
    assert set(search["seen"]) == {result["id"] for result in run["results"] if result["kind"] == "role"}
    assert saved_searches.due(root) == [] and saved_searches.run_due(root, reviewer=ai, transport=Web()) == []
    saved_searches.update(root, search["id"], weekly=True, max_web_calls=12)
    # A role collected since the search was saved is new; the ones it showed before aren't.
    monkeypatch.setattr(finder, "workspace_corpus", lambda _root: COLLECTED)
    counted = _day_count(root)
    (ran,) = saved_searches.run_due(root, reviewer=ai, transport=Web())
    weekly = finder.read_run(root, ran)
    assert weekly["limits"]["tool_calls"] == 12 and weekly["saved_search"] == search["id"]
    titles = {result["id"]: result["title"] for result in weekly["results"]}
    assert [titles[identifier] for identifier in weekly["only_new"]] == ["Hardware Test Intern"]
    assert _day_count(root) == counted + 1  # one weekly run counts once
    (current,) = saved_searches.listed(root)
    assert current["last_run_id"] == ran and current["new"] == weekly["only_new"]
    # Not due again for a week; due after it.
    assert saved_searches.run_due(root, reviewer=ai, transport=Web()) == []
    later = datetime.now(UTC) + timedelta(days=8)
    assert [row["id"] for row in saved_searches.due(root, later)] == [search["id"]]
    (again,) = saved_searches.run_due(root, later, reviewer=ai, transport=Web())
    assert finder.read_run(root, again)["only_new"] == []
    # It never saves, dismisses or applies.
    assert ideas.items(root) == [] and not finder.decisions(root)["dismissed"]
    # Turned off, nothing runs.
    saved_searches.update(root, search["id"], weekly=False)
    assert saved_searches.run_one(root, search["id"], reviewer=ai, transport=Web()) is None


def test_a_weekly_run_respects_the_daily_ai_limit(root):  # noqa: F811
    from opportunity_discovery.home_settings import HomeSettings, save_settings

    ai = FakeAI()
    run = test_find_ai.find(root, ai)
    search = saved_searches.save(root, run["id"])
    saved_searches.update(root, search["id"], weekly=True)
    save_settings(root, HomeSettings(auto_evaluate=True, daily_cap=1))
    reviewed = len(ai.review_sent)
    (ran,) = saved_searches.run_due(root, reviewer=ai, transport=Web())
    assert finder.read_run(root, ran)["review"]["status"] == "limit" and len(ai.review_sent) == reviewed


def test_saved_search_limits_are_checked(root):  # noqa: F811
    run = test_find_ai.find(root, FakeAI())
    search = saved_searches.save(root, run["id"], "LA hardware")
    with pytest.raises(Exception, match="1 to 100"):
        saved_searches.update(root, search["id"], max_web_calls=500)
    assert saved_searches.remove(root, search["id"]) == []


# ---------- follow-up C: a saved search shows its whole request ----------

LONG_REQUEST = "Summer 2027 hardware internships near LA, hands-on at small teams, no pure software."


def test_a_saved_search_is_shown_by_its_whole_request_and_stays_off_after_a_reload(root):  # noqa: F811
    run = test_find_ai.find(root, FakeAI(), text=LONG_REQUEST)
    search = saved_searches.save(root, run["id"])
    assert search["name"] == LONG_REQUEST and not search["named"]
    assert search["weekly"] is False
    (reloaded,) = saved_searches.listed(root)  # read again from the workspace, as after a restart
    assert reloaded["name"] == LONG_REQUEST and reloaded["weekly"] is False
    assert saved_searches.run_due(root, reviewer=FakeAI(), transport=Web()) == []


def test_an_earlier_cut_off_name_shows_the_whole_request_and_a_custom_name_stays(root):  # noqa: F811
    from student_workspace.state import atomic_json, read_json

    run = test_find_ai.find(root, FakeAI(), text=LONG_REQUEST)
    custom = saved_searches.save(root, run["id"], "LA hardware")
    plain = saved_searches.save(root, run["id"])
    path = saved_searches._path(root)
    data = read_json(path, {})
    # As this build stored them before the fix: no `named`, the request cut at 80 characters, and
    # a label the student typed that isn't the request's start.
    for identifier, name in ((plain["id"], LONG_REQUEST[:80]), (custom["id"], "LA hardware")):
        data["searches"][identifier].pop("named")
        data["searches"][identifier]["name"] = name
    atomic_json(path, data)
    before = path.read_text()
    shown = {row["id"]: row for row in saved_searches.listed(root)}
    assert LONG_REQUEST[:80].endswith("no pure softw")
    assert shown[plain["id"]]["name"] == LONG_REQUEST and not shown[plain["id"]]["named"]
    assert shown[custom["id"]]["name"] == "LA hardware" and shown[custom["id"]]["named"]
    assert path.read_text() == before  # showing them rewrote nothing
    renamed = saved_searches.update(root, plain["id"], name="Weekly hardware")
    assert renamed["name"] == "Weekly hardware" and renamed["named"]


# ---------- follow-up D: an earlier result keeps its own count and list ----------


class MoreWeb(Web):
    """The synthetic provider, plus one more company that only a follow-up's search finds."""

    def __call__(self, url, headers, body, timeout):
        from opportunity_discovery import web_search
        from tests.test_find_flow import FILLER

        if url == web_search.SEARCH_URL and "Ventura" in body["query"]:
            self.sent.append(body)
            text = f"Ventura Analog designs analog hardware based in Los Angeles. {FILLER}"
            hit = {"url": "https://ventura-analog.invalid/", "title": "Ventura Analog", "text": text}
            return 200, {"results": [{**hit, "extras": {"links": []}}]}
        return super().__call__(url, headers, body, timeout)


def test_each_earlier_result_keeps_its_own_count_and_list_after_a_reload(root):  # noqa: F811
    web = MoreWeb()
    ai = Conversing(
        [
            {
                "reply": "Searching for more.",
                "action": "search",
                "queries": ["analog labs Ventura internship"],
            },
            {"reply": "Choosing again.", "action": "review", "queries": []},
            {"reply": "It's a small lab.", "action": "answer", "queries": []},
        ]
    )
    run = test_find_ai.find(root, ai, web=web)
    original = [result["id"] for result in run["results"]]
    run = find_follow_up.follow_up(root, run["id"], "more like the first one", reviewer=ai, transport=web)
    searched = [result["id"] for result in run["results"]]
    assert len(searched) > len(original)  # the search found more, so the totals differ
    run = find_follow_up.follow_up(root, run["id"], "smaller companies", reviewer=ai, transport=web)
    run = find_follow_up.follow_up(root, run["id"], "why the first?", reviewer=ai, transport=web)
    assert len(run["rounds"]) == 2  # an answer alone adds no round
    reloaded = finder.read_run(root, run["id"])  # read again from the workspace, as after a restart
    first, second = reloaded["rounds"]
    assert first["count"] == len(original) and first["result_ids"] == original
    # The re-review was over the same results as the search before it.
    assert second["count"] == len(searched) and second["result_ids"] == searched
    assert isinstance(first["left_out"], dict) and first["duplicates"] >= 0
    assert find_follow_up.show_round(root, run["id"], 0)["count"] == len(original)


# ---------- which roles reach the AI ----------


def _typed(index, title, kind, disagrees=(), employer="Synthetic"):
    row = _candidate(f"opp_{index:016x}", opening="listed")
    row["facts"] = {**row["facts"], "role_type": kind}
    return {**row, "title": title, "employer": employer, "disagrees": list(disagrees)}


def test_senior_roles_never_crowd_internships_out_of_the_review():
    # The order the search gives: hundreds of senior roles that share a keyword come first.
    senior = [
        _typed(index, f"Senior Engineer {index}", "experienced", ["another role type"])
        for index in range(find_review.SKIM + 50)
    ]
    interns = [_typed(1000 + index, f"AI Intern {index}", "intern") for index in range(70)]
    ai = TwoPass(read=[interns[5]["id"]])
    find_review.review([*senior, *interns], FILTERS, ai, {})
    skimmed = [row[0] for row in ai.skimmed[0]["entries"]]
    assert {row["id"] for row in interns} <= set(skimmed)
    read = [row["result_id"] for row in ai.reviewed[0]["candidates"]]
    # Places the skim leaves unused go to internships, never to a senior role.
    assert read[0] == interns[5]["id"] and len(read) == find_review.READ
    assert set(read) <= {row["id"] for row in interns}


def test_the_same_role_listed_twice_is_read_once():
    listed = [
        _typed(1, "Flight Software Internship (Summer 2027)", "intern", employer="Apex Technology, Inc."),
        _typed(2, "Flight Software Internship - Summer 2027", "intern", employer="Apex Technology Inc"),
        _typed(3, "Flight Software Internship (Summer 2027)", "intern", employer="Other Labs"),
    ]
    kept = find_review.reading_order(listed, FILTERS)
    assert [row["id"] for row in kept] == [listed[0]["id"], listed[2]["id"]]


def test_roles_a_follow_up_names_are_read_whatever_the_skim_chose():
    roles = [_typed(index, f"AI Intern {index}", "intern") for index in range(400)]
    ai = TwoPass(read=[roles[1]["id"]])
    find_review.review(roles, FILTERS, ai, {}, first=[roles[399]["id"]])
    assert ai.reviewed[0]["candidates"][0]["result_id"] == roles[399]["id"]


def test_a_failed_second_choice_keeps_the_picks_on_screen(root):  # noqa: F811
    ai = Conversing([{"reply": "Two more are Apex and Simbe.", "action": "review", "queries": []}])
    run = test_find_ai.find(root, ai)
    first = run["review"]

    def fail(*_args, **_kwargs):
        raise RuntimeError("timed out")

    ai.review = fail
    run = find_follow_up.follow_up(root, run["id"], "more software ones", reviewer=ai, transport=Web())
    assert run["review"] == first and not run["rounds"]
    assert "haven't changed" in run["follow_ups"][-1]["reply"]


def test_a_heading_is_never_listed_as_a_requirement():
    from opportunity_discovery.fit import requirements

    text = (
        "MINIMUM JOB QUALIFICATIONS:\nBachelor's degree\nMINIMUM JOB QUALIFICATIONS:\n3 years of support\n"
        "PREFERRED JOB QUALIFICATIONS:\nNetwork+ certification"
    )
    assert requirements(text) == [
        {"text": "Bachelor's degree", "mandatory": True},
        {"text": "3 years of support", "mandatory": True},
        {"text": "Network+ certification", "mandatory": False},
    ]
