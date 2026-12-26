"""The AI-led Find (Stage 1): the AI reads the request and writes the searches, sees more of
what was found, and only four rules hold its picks. A fake AI and synthetic pages only."""

import json

import pytest
from student_workspace.state import read_json

from opportunity_discovery import auto_evaluation, find_flow, find_review, find_understand, finder, web_search
from opportunity_discovery.finder import Corpus, Filters, SearchRequest
from opportunity_discovery.home_settings import HomeSettings, save_settings
from tests import test_find_flow
from tests.test_find_flow import PROFILE, PROJECTS, Web

root = test_find_flow.root

REQUEST = "hands-on hardware internship near LA this summer, small teams, no pure software"
WANTS = ["small teams", "no pure software"]


def understood(**change):
    read = {
        "location": "Los Angeles",
        "term": "summer 2027",
        "kind_of_opportunity": "internship",
        "level": None,
        "interests": ["hardware"],
        "other_wants": WANTS,
    }
    return read | change


class FakeAI:
    """Reads the request and reviews, from scripts, and records everything it was sent."""

    def __init__(self, reads=None, reviews=None, available=True):
        self.reads = reads or [
            {
                "understood": understood(),
                "queries": [
                    {"query": "small hardware companies Los Angeles internship", "explores": False},
                    {"query": "analog test lab internship California", "explores": True},
                ],
                "question": None,
            }
        ]
        self.reviews = reviews or [{"verdict": "Nothing stands out.", "matches": [], "also_consider": []}]
        self.ok = available
        self.read_sent: list[dict] = []
        self.review_sent: list[dict] = []

    def available(self):
        return self.ok

    def understand(self, payload):
        self.read_sent.append(payload)
        answer = self.reads[min(len(self.read_sent), len(self.reads)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return json.loads(json.dumps(answer)), {"model": "fake-model", "input_tokens": 7, "output_tokens": 3}

    def review(self, evidence, feedback=None):
        self.review_sent.append(evidence)
        answer = self.reviews[min(len(self.review_sent), len(self.reviews)) - 1]
        if callable(answer):
            answer = answer(evidence)
        return answer, {"model": "fake-model", "source": "api_key", "chosen": "test", "input_tokens": 10}


def find(root, ai, *, text=REQUEST, filters=None, edited=frozenset(), corpus=None, web=None, notice=True):
    request = SearchRequest(text=text, filters=filters or Filters(kinds=["role"]), mode="combined")
    return find_flow.run(
        root,
        request,
        corpus=corpus or Corpus(),
        profile=PROFILE,
        projects=PROJECTS,
        transport=web or Web(),
        reviewer=ai,
        edited=edited,
        notice_seen=notice,
    )


def test_the_ai_reads_the_whole_request_and_its_wants_reach_both_calls_but_never_exa(root):
    ai = FakeAI()
    web = Web()
    run = find(root, ai, web=web)
    # The chips show what the AI understood, the other wants included.
    assert run["filters"]["other_wants"] == WANTS and run["filters"]["location"] == "Los Angeles"
    assert run["origins"]["other_wants"] == "ai" and run["reading"]["mode"] == "ai"
    (read,) = ai.read_sent
    assert read["request"] == REQUEST and read["today"]
    (review,) = ai.review_sent
    assert review["request"] == REQUEST and review["understood"]["other_wants"] == WANTS
    # Exa gets only the AI's searches: never the request or its wants.
    sent = json.dumps(web.sent)
    assert "no pure software" not in sent and "small teams" not in sent and REQUEST not in sent
    queries = [body["query"] for body in web.sent if "query" in body]
    assert queries == [
        "small hardware companies Los Angeles internship",
        "analog test lab internship California",
    ]
    # One Find made two calls and counts once toward the daily cap.
    assert run["ai"]["calls"] == 2 and run["ai"]["tokens"] == {"input": 17, "output": 3}
    day = next(iter(auto_evaluation.find_reviews(root)["days"]))
    assert auto_evaluation.find_reviews(root)["days"][day] == 1


def test_a_private_search_is_left_out_and_the_rest_are_sent(root):
    ai = FakeAI(
        reads=[
            {
                "understood": understood(),
                "queries": [
                    {"query": "Avery Example hardware internship", "explores": False},
                    {"query": "hardware internship Los Angeles", "explores": False},
                ],
                "question": None,
            }
        ]
    )
    web = Web()
    run = find(root, ai, web=web)
    queries = [body["query"] for body in web.sent if "query" in body]
    assert queries == ["hardware internship Los Angeles"]
    progress = " ".join(step["text"] for step in run["progress"])
    assert "Left out 1 search that would have included private details." in progress
    assert "Avery" not in json.dumps(run["progress"])


def test_the_students_name_contact_details_and_private_notes_never_reach_either_ai_call(root):
    from student_workspace import reusable_facts

    reusable_facts.correct(root, "github", "https://github.com/avery-example-private")
    projects = [
        {"id": "p1", "title": "Bench Synth", "text": "Built analog circuits.", "note": "PRIVATE NOTE"}
    ]
    ai = FakeAI()
    request = SearchRequest(text=REQUEST, filters=Filters(kinds=["role"]), mode="combined")
    find_flow.run(
        root, request, corpus=Corpus(), profile=PROFILE, projects=projects, transport=Web(), reviewer=ai
    )
    for payload in (*ai.read_sent, *ai.review_sent):
        text = json.dumps(payload)
        assert "Avery" not in text and "avery-example-private" not in text and "PRIVATE NOTE" not in text
    background = ai.read_sent[0]["background"]
    assert background["projects"] == [{"title": "Bench Synth", "bullets": "Built analog circuits."}]
    assert background["interests"] == ["hardware", "analog"]


def test_a_field_set_by_hand_wins_and_stays_when_the_request_changes(root):
    ai = FakeAI(reads=[{"understood": understood(location="San Diego"), "queries": [], "question": None}])
    typed = Filters(location="Pasadena", kinds=["role"])
    run = find(root, ai, text="hardware internships near San Diego", filters=typed, edited={"location"})
    assert run["filters"]["location"] == "Pasadena" and run["origins"]["location"] == "you"
    assert ai.read_sent[0]["student_set"] == {"location": "Pasadena"}
    # The interests weren't set by hand, so the AI's reading is used for them.
    assert run["filters"]["interests"] == ["hardware"] and run["origins"]["interests"] == "ai"


def test_only_edited_chips_search_again_with_them():
    current = Filters(location="Irvine", interests=["rf"], kinds=["role"])
    read = {"location": "Los Angeles", "interests": ["hardware"], "other_wants": ["small teams"]}
    merged = find_understand.merge(read, current, {"location", "interests"})
    assert (
        merged.location == "Irvine" and merged.interests == ["rf"] and merged.other_wants == ["small teams"]
    )


def test_anywhere_in_california_runs_a_search_and_a_question_is_never_asked_twice(root):
    ask = "Which part of California, or anywhere?"
    ai = FakeAI(
        reads=[
            {"understood": understood(location=None), "queries": [], "question": ask},
            {"understood": understood(location="California"), "queries": [], "question": ask},
        ]
    )
    first = find(root, ai, text="analog internships in California")
    assert first["status"] == "question" and first["question"] == ask
    assert ai.read_sent[0]["earlier_questions"] == []
    # The answer is broad: the same question isn't asked again, and the search runs broadly.
    second = find(root, ai, text="anywhere in California")
    assert second["status"] in {"done", "partial"} and second.get("question") is None
    assert second["filters"]["location"] == "California"
    assert ai.read_sent[1]["earlier_questions"] == [ask]


def test_anywhere_in_california_runs_a_search_in_the_assistant(root, monkeypatch):
    from student_workspace.agent import ToolContext
    from student_workspace.agent import opportunity_evaluation as evaluation
    from student_workspace.agent.privacy import clean_text

    from opportunity_discovery import agent

    ai = FakeAI(reads=[{"understood": understood(location="California"), "queries": [], "question": None}])
    monkeypatch.setattr(evaluation, "OpportunityEvaluator", lambda _root: ai)
    # No web search here: the Assistant's Find would use the real transport.
    monkeypatch.delenv(web_search.ENV_KEY)
    context = ToolContext(root, {}, lambda: None, lambda *_: {}, lambda *_: {}, clean_text)
    tool = {tool.name: tool for tool in agent.declare().tools}["find_roles_and_companies"]
    found = tool.invoke(
        context,
        {
            "request": "anything interesting anywhere in California",
            "location": None,
            "term": None,
            "interests": None,
            "kinds": None,
        },
    )
    assert found["question"] is None and found["filters"]["location"] == "California"
    assert found["status"] in {"done", "partial"}


def _role(index, title, *, via="description", keyword=True, origin="collected"):
    return {
        "id": f"opp_{index:016x}",
        "kind": "role",
        "title": title,
        "origin": origin,
        "via": via,
        "opening": "listed",
        "matched": {"keyword": keyword},
    }


def test_exploration_results_and_roles_without_a_keyword_reach_the_ai():
    ordinary = [_role(index, "Hardware Intern") for index in range(80)]
    explored = [_role(100 + index, "Explored Intern", via="explore-area") for index in range(10)]
    pool = find_review.select_pool([*ordinary, *explored])
    assert len(pool) == find_review.POOL
    assert sum(result["via"] != "description" for result in pool) == 10
    # Unused reserved places go back to the others.
    assert len(find_review.select_pool([_role(index, "Intern") for index in range(90)])) == find_review.POOL
    # Sources take turns, so one source can't fill the pool.
    mixed = [_role(index, "Intern") for index in range(80)] + [
        _role(200 + index, "Web Intern", origin="web") for index in range(5)
    ]
    assert sum(result["origin"] == "web" for result in find_review.select_pool(mixed)) == 5


def test_a_role_without_an_interest_keyword_can_reach_the_ai(root):
    roles = [
        {
            "opportunity_id": "opp_" + "1" * 16,
            "title": "Electronics Test Intern",
            "organization": "Synthetic Test Labs",
            "official_url": "https://synthetic-test-labs.invalid/jobs/1",
            "location_text": "Torrance, CA",
            "engagement_type": "internship",
            "requirements_text": "Bench measurements with oscilloscopes.",
        }
    ]
    ai = FakeAI(reads=[{"understood": understood(interests=["hardware"]), "queries": [], "question": None}])
    run = find(root, ai, corpus=Corpus(roles=roles))
    sent = [row["title"] for row in ai.review_sent[0]["candidates"]]
    assert "Electronics Test Intern" in sent
    plain = find(
        root,
        FakeAI(available=False),
        filters=Filters(interests=["hardware"], kinds=["role"]),
        edited={"interests"},
        corpus=Corpus(roles=roles),
    )
    # Without AI the keyword still decides what the description's search keeps; the role can
    # only turn up through the any-field exploration, and is never a match.
    found = [result for result in plain["results"] if result["title"] == "Electronics Test Intern"]
    assert all(result["via"] != "description" for result in found)
    matched = {row["result_id"] for row in plain["review"]["matches"]}
    assert not matched & {result["id"] for result in found}
    (local,) = [
        result
        for result in run["results"]
        if result.get("via") == "description" and result["origin"] == "collected"
    ]
    assert local["title"] == "Electronics Test Intern" and local["matched"]["keyword"] is False


def test_when_the_ai_recommends_nothing_the_agreeing_results_are_shown_under_a_line(root):
    ai = FakeAI(reviews=[{"verdict": "Nothing fits well.", "matches": [], "also_consider": []}])
    run = find(
        root,
        ai,
        filters=Filters(
            location="Los Angeles", interests=["hardware"], kinds=["role"], engagement=["internship"]
        ),
        edited={"location", "interests", "engagement"},
    )
    review = run["review"]
    assert review["mode"] == "ai" and review["verdict"] == "Nothing fits well."
    assert review["fallback"]["line"] == find_review.NOTHING_LINE
    titles = {result["id"]: result["title"] for result in run["results"]}
    assert [titles[row["result_id"]] for row in review["fallback"]["matches"]] == [
        "Hardware Engineering Intern"
    ]


@pytest.mark.parametrize("state", ["disconnected", "limit", "no-key", "failed"])
def test_find_works_and_says_so_without_ai_without_a_key_and_at_the_limit(root, monkeypatch, state):
    ai = FakeAI(available=state != "disconnected")
    if state == "limit":
        save_settings(root, HomeSettings(daily_cap=1))
        auto_evaluation.record_find_review(root, {})
    if state == "no-key":
        monkeypatch.delenv(web_search.ENV_KEY)
    if state == "failed":
        ai.reads = [RuntimeError("The AI request timed out.")]
    run = find(root, ai)
    assert run["status"] in {"done", "partial"} and run["results"] is not None
    if state == "disconnected":
        assert run["reading"]["line"] == find_understand.PATTERNS_LINE
        assert run["review"]["line"] == find_review.NO_AI_LINE
    if state == "limit":
        assert run["reading"]["line"] == find_understand.PATTERNS_LINE
        assert run["review"]["warning"] and "limit" in run["review"]["line"]
        assert ai.read_sent == [] and ai.review_sent == []
    if state == "no-key":
        assert run["sources"]["web"]["status"] == "not_configured"
        assert "Exa key" in run["sources"]["web"]["detail"]
    if state == "failed":
        assert run["reading"]["line"] == find_understand.FAILED_LINE and run["review"]["mode"] == "ai"
        # Still counted once: the request-reading call was made.
        assert sum(auto_evaluation.find_reviews(root)["days"].values()) == 1


def test_without_the_notice_the_request_isnt_sent_to_ai(root):
    ai = FakeAI()
    run = find(root, ai, notice=False)
    assert ai.read_sent == [] and run["reading"]["line"] == find_flow.NOTICE_LINE
    assert read_json(finder._file(root, "ai-notice.json"), {}) == {}
    assert web_search.settings(root)["ai_notice_seen"] is False
    web_search.notice_seen(root)
    assert web_search.settings(root)["ai_notice_seen"] is True
    assert "Find sends your request" in web_search.settings(root)["ai_notice"]


def test_cancel_stops_waiting_for_the_ai_and_keeps_what_was_found(root):
    import threading

    started = threading.Event()
    release = threading.Event()

    class Slow(FakeAI):
        def review(self, evidence, feedback=None):
            started.set()
            release.wait(10)
            return super().review(evidence, feedback)

    ai = Slow()
    request = SearchRequest(text=REQUEST, filters=Filters(kinds=["role"]), mode="combined")
    state = finder.new_run(root, request)
    threading.Thread(target=lambda: (started.wait(10), finder.cancel(root, state["id"])), daemon=True).start()
    run = find_flow.run(
        root,
        request,
        corpus=Corpus(),
        profile=PROFILE,
        projects=PROJECTS,
        transport=Web(),
        reviewer=ai,
        run=state,
    )
    release.set()
    assert run["status"] == "cancelled" and run["results"]
    assert "Stopped" in run["review"]["line"]
