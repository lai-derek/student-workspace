"""The unified Find flow: request fields, facts, the AI review and its rules, and the result
without AI. Synthetic pages and a fake reviewer only; nothing reaches a real service."""

import queue
import threading
from datetime import date

import pytest
from student_workspace import reusable_facts

from opportunity_discovery import auto_evaluation, find_facts, find_flow, find_review, finder, web_search
from opportunity_discovery.finder import Corpus, Filters, SearchRequest
from opportunity_discovery.home_settings import HomeSettings, save_settings
from tests.test_review import make_workspace

HOME = "https://synthetic-circuits.invalid/"
CAREERS = HOME + "careers"
FILLER = " ".join(["We build careful analog and mixed-signal hardware for test instruments."] * 4)
CAREERS_TEXT = f"""# Careers at Synthetic Circuits
{FILLER}

[Hardware Engineering Intern]({HOME}jobs/hardware-engineering-intern)
Location: El Segundo, CA
Summer 2027 · $34 per hour

[GTM Engineer, New Grad]({HOME}jobs/gtm-engineer-new-grad)
Location: San Francisco, CA
Full-time

[Senior Firmware Engineer]({HOME}jobs/senior-firmware-engineer)
Location: Torrance, CA
Full-time
"""
POSTINGS = {
    f"{HOME}jobs/hardware-engineering-intern": "Requirements\nAnalog circuits and oscilloscopes.",
    f"{HOME}jobs/gtm-engineer-new-grad": "Requirements\nSales tooling and hardware customers.",
    f"{HOME}jobs/senior-firmware-engineer": "Requirements\n5+ years of firmware for hardware products.",
}
SAN_DIEGO = "https://harbor-labs.invalid/"
SAN_DIEGO_CAREERS = SAN_DIEGO + "careers"
SAN_DIEGO_TEXT = f"""# Join Harbor Labs
{FILLER}

[Analog Hardware Intern]({SAN_DIEGO}jobs/analog-hardware-intern)
Location: San Diego, CA
"""
FILTERS = Filters(
    location="Los Angeles",
    term="summer 2027",
    interests=["hardware"],
    kinds=["role"],
    engagement=["internship"],
    level="beginner",
)
PROFILE = {
    "schema_version": "1.0",
    "interest_keywords": ["hardware", "analog"],
    "majors": ["Electrical Engineering"],
}
PROJECTS = [
    {
        "id": "p1",
        "title": "Bench Synth",
        "text": "Built analog circuits and measured them with oscilloscopes.",
    }
]


class Web:
    """A synthetic search provider: LA results for the description, San Diego for the wider area."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.sent.append(body)
        if url == web_search.SEARCH_URL:
            if "California" in body["query"]:
                return 200, {"results": [_hit(SAN_DIEGO, "Harbor Labs", SAN_DIEGO_CAREERS)]}
            return 200, {"results": [_hit(HOME, "Synthetic Circuits", CAREERS)]}
        texts = {CAREERS: CAREERS_TEXT, SAN_DIEGO_CAREERS: SAN_DIEGO_TEXT, **POSTINGS}
        return 200, {
            "results": [{"url": item, "text": texts[item]} for item in body["urls"] if item in texts]
        }


def _hit(home: str, name: str, careers: str) -> dict:
    return {
        "url": home,
        "title": name,
        "text": f"{name} designs analog hardware based in Los Angeles. {FILLER}",
        "extras": {"links": [careers]},
    }


class Reviewer:
    """A fake AI reviewer that answers from a script and records what it was sent."""

    def __init__(self, answers: list[dict], available: bool = True) -> None:
        self.answers = answers
        self.ok = available
        self.sent: list[tuple[dict, list[str] | None]] = []

    def available(self) -> bool:
        return self.ok

    def review(self, evidence, feedback=None):
        self.sent.append((evidence, feedback))
        answer = self.answers[min(len(self.sent), len(self.answers)) - 1]
        return answer, {
            "model": "fake-model",
            "source": "api_key",
            "chosen": "test",
            "input_tokens": 10,
            "output_tokens": 5,
        }


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setenv(web_search.ENV_KEY, "synthetic-key-not-real")
    reusable_facts.correct(root, "given_name", "Avery")
    reusable_facts.correct(root, "family_name", "Example")
    return root


def find(root, reviewer, *, filters=FILTERS, mode="combined", corpus=None, web=None):
    request = SearchRequest(text="beginner internship I fit the profile for", filters=filters, mode=mode)
    return find_flow.run(
        root,
        request,
        corpus=corpus or Corpus(),
        profile=PROFILE,
        projects=PROJECTS,
        transport=web or Web(),
        reviewer=reviewer,
    )


def ids(run, title):
    return next(result["id"] for result in run["results"] if result.get("title") == title)


# ---------- 3.1 request → fields ----------


def test_fit_my_profile_fills_interests_and_beginner_sets_the_level():
    read = finder.interpret(
        "beginner internship i fit the profile for in Los Angeles", PROFILE, date(2026, 12, 21)
    )
    filters = read["filters"]
    assert filters["interests"] == ["hardware", "analog"] and read["origins"]["interests"] == "profile"
    assert any("from your opportunity profile" in note for note in read["notes"])
    assert filters["level"] == "beginner" and filters["engagement"] == ["internship"]
    assert filters["location"] == "Los Angeles" and read["question"] is None
    for phrase in ("roles for me", "what I'm qualified for", "based on my background", "internships I fit"):
        assert finder.interpret(f"{phrase} near Pasadena", PROFILE, date(2026, 12, 21))["filters"][
            "interests"
        ]
    assert (
        finder.interpret("entry level jobs in Irvine", PROFILE, date(2026, 12, 21))["filters"]["level"]
        == "beginner"
    )
    assert (
        finder.interpret("my first internship in Irvine", PROFILE, date(2026, 12, 21))["filters"]["level"]
        == "beginner"
    )


def test_a_broad_place_is_searched_broadly_not_asked_about():
    read = finder.interpret("hardware internships anywhere in California", PROFILE, date(2026, 12, 21))
    assert read["filters"]["location"] == "California" and read["question"] is None
    lower = finder.interpret("hardware internship in los angeles", PROFILE, date(2026, 12, 21))
    assert lower["filters"]["location"] == "Los Angeles" and lower["question"] is None


def test_the_result_is_shown_before_the_ai_reads_the_chosen_roles_skills(root):
    """Reading skills takes the AI a minute or more, so nobody waits for it."""
    asked, release = queue.Queue(), threading.Event()

    class Slow(Reviewer):
        def skills(self, postings):
            asked.put([row["role_id"] for row in postings["roles"]])
            release.wait(10)
            raise RuntimeError("too slow")  # only the names are lost

    empty = {"verdict": "", "matches": [], "also_consider": [], "assessments": []}
    intern = ids(find(root, Reviewer([empty])), "Hardware Engineering Intern")
    pick = {"result_id": intern, "why": "Analog circuits work.", "uses": []}
    try:
        run = find(root, Slow([{**empty, "verdict": "One fits.", "matches": [pick]}]))
        assert run["status"] == "done"  # while the skills are still being read
        assert asked.get(timeout=10) == [intern]
    finally:
        release.set()


# ---------- 3.3 facts and the GTM regression ----------


def test_role_types_and_metros():
    def kind(title, engagement="unknown"):
        return find_facts.role_type({"kind": "role", "title": title, "engagement": engagement})

    assert kind("Hardware Engineering Intern") == "intern"
    assert kind("GTM Engineer, New Grad") == "new-grad"
    assert kind("Graduate Hardware Engineer") == "new-grad"
    assert kind("Senior Firmware Engineer") == "experienced"
    assert kind("Hardware Engineer II") == "experienced"
    assert kind("Staff Engineer") == "experienced"
    assert kind("Hardware Engineer", "internship") == "intern"
    assert kind("Hardware Engineer") == "unknown"
    assert find_facts.metro_of("El Segundo, CA") == "Greater Los Angeles"
    assert find_facts.metro_of("Long Beach") == "Greater Los Angeles"
    assert find_facts.metro_of("La Jolla, CA") == "San Diego"
    assert find_facts.metro_of("Irvine, CA") == "Orange County"
    assert find_facts.metro_of("San Francisco, CA") == "Bay Area"
    assert "Orange County" in find_facts.ADJACENT["Greater Los Angeles"]


# ---------- 3.5 locations respect the state ----------


@pytest.mark.parametrize(
    ("place", "wanted"),
    [
        ("New Orleans, LA", "Los Angeles"),
        ("Baton Rouge, LA", "Los Angeles"),
        ("Pasadena, TX", "Los Angeles"),
        ("Glendale, AZ", "Los Angeles"),
        ("Lakewood, CO", "Los Angeles"),
        ("Carson City, NV", "Los Angeles"),
        ("Riverside, IL", "Inland Empire"),
        ("Toronto, Ontario", "Inland Empire"),
    ],
)
def test_a_place_in_another_state_or_country_is_not_a_california_metro(place, wanted):
    assert find_facts.metro_of(place) is None
    assert finder.location_match(wanted, place) == "mismatch"


@pytest.mark.parametrize(
    ("place", "metro"),
    [
        ("Los Angeles, CA", "Greater Los Angeles"),
        ("El Segundo, CA", "Greater Los Angeles"),
        ("Long Beach", "Greater Los Angeles"),
        ("LA", "Greater Los Angeles"),
        ("LA area", "Greater Los Angeles"),
        ("Pasadena, California, United States", "Greater Los Angeles"),
        ("Los Angeles, CA; Austin, TX", "Greater Los Angeles"),
        ("Ontario, CA", "Inland Empire"),
        ("Riverside, CA", "Inland Empire"),
    ],
)
def test_california_places_keep_their_metro(place, metro):
    assert find_facts.metro_of(place) == metro
    wanted = "Los Angeles" if metro == "Greater Los Angeles" else "Inland Empire"
    assert finder.location_match(wanted, place) == "match"


@pytest.mark.parametrize(
    ("wanted", "place", "expected"),
    [
        ("California", "Costa Mesa, CA (OC-00)", "match"),
        ("California", "San Francisco", "match"),
        ("California", "Quincy, MA; Costa Mesa, CA", "match"),
        ("California, USA", "Los Angeles", "match"),
        ("California", "New York, NY", "mismatch"),
        ("California", "Remote - Texas", "mismatch"),
        ("California", "Remote Spain", "mismatch"),
        ("California", "Remote, US", "match"),
        ("California", "San Francisco, CA, New York City, NY, Remote", "match"),
        ("SoCal", "Irvine, CA", "match"),
        ("Southern California", "Palo Alto, CA", "mismatch"),
        ("Texas", "Austin, TX", "match"),
        ("Texas", "Tucson, AZ", "mismatch"),
    ],
)
def test_a_whole_state_or_region_takes_in_its_cities(wanted, place, expected):
    assert finder.location_match(wanted, place) == expected


def test_equal_roles_are_not_ordered_by_name_and_one_employer_leaves_room():
    names = [f"{letter}{number}" for letter in "abcdefghij" for number in range(4)]
    rows = [{"id": f"opp_{name}", "employer": name[0]} for name in names]
    ordered = finder.rank(rows)
    assert [row["id"] for row in ordered] != sorted(row["id"] for row in rows)
    assert ordered == finder.rank(list(reversed(rows)))
    crowded = [{"id": str(n), "employer": "Big"} for n in range(20)] + [{"id": "x", "employer": "Small"}]
    assert "x" in [row["id"] for row in finder.spread(crowded)[:7]]


def test_a_wide_search_saves_only_the_best_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(finder, "KEPT_ROLES", 5)
    root = make_workspace(tmp_path)
    roles = [
        {
            "opportunity_id": f"opp_{number:03}",
            "title": "Senior Hardware Lead" if number < 20 else "Hardware Intern",
            "organization": f"Example {number}",
            "location_text": "San Jose, CA",
            "canonical_url": f"https://example.org/{number}",
        }
        for number in range(25)
    ]
    request = SearchRequest(
        text="", filters=Filters(location="California", interests=["hardware"], engagement=["internship"])
    )
    run = finder.run_local(root, request, corpus=Corpus(roles=roles))
    assert {row["title"] for row in run["results"]} == {"Hardware Intern"}
    assert len(run["results"]) == 5 and run["excluded"]["lower in the order"] == 20


def test_long_text_is_cut_at_a_sentence():
    text = "Two strong fits. " + "word " * 100
    assert find_review._sentences(text, 100) == "Two strong fits."
    assert find_review._sentences("Short.", 100) == "Short."


def test_a_city_in_another_metro_or_a_broad_region():
    assert finder.location_match("Los Angeles", "La Jolla, CA") == "mismatch"
    assert finder.location_match("Los Angeles", "Southern California") == "match"
    # "Headquarters" doesn't say where, so it can't rule a role out.
    assert finder.location_match("Los Angeles", "Headquarters") == "unknown"
    assert finder.location_match("Los Angeles", "Multiple US Locations") == "unknown"
    assert finder.location_match("Austin, TX", "Austin, TX") == "match"


def test_gtm_new_grad_is_never_a_match_and_web_roles_keep_their_own_place(root):
    # Without AI: only roles whose facts agree with every part of the description match.
    run = find(root, Reviewer([], available=False))
    by_title = {result["title"]: result for result in run["results"] if result["kind"] == "role"}
    intern = by_title["Hardware Engineering Intern"]
    gtm = by_title["GTM Engineer, New Grad"]
    senior = by_title["Senior Firmware Engineer"]
    # Each web role takes the place its own lines state, not the company's.
    assert intern["evidence"]["location"]["value"] == "El Segundo, CA"
    assert gtm["evidence"]["location"]["value"] == "San Francisco, CA" and gtm["facts"]["metro"] == "Bay Area"
    assert gtm["facts"]["role_type"] == "new-grad" and senior["facts"]["role_type"] == "experienced"
    assert intern["facts"]["pay"] == "$34 per hour"
    matched = {row["result_id"] for row in run["review"]["matches"]}
    assert matched == {intern["id"]}
    assert "another role type" in gtm["disagrees"] and "needs more experience" in senior["disagrees"]
    assert run["review"]["mode"] == "no-ai" and run["review"]["also_consider"] == []
    assert run["review"]["line"] == find_review.NO_AI_LINE
    # Everything found stays inspectable, with left-out counts by reason.
    assert run["left_out"]["another role type"] == 2


def test_the_review_can_never_put_a_new_grad_role_among_the_matches(root):
    first = Reviewer([])
    run = find(root, Reviewer([], available=False))
    intern, gtm = ids(run, "Hardware Engineering Intern"), ids(run, "GTM Engineer, New Grad")
    bad = {
        "matches": [
            {"result_id": gtm, "why": "Strong hardware company.", "uses": []},
            {"result_id": intern, "why": "Analog circuits work in El Segundo.", "uses": ["Bench Synth"]},
        ],
        "also_consider": [],
        "assessments": [],
    }
    first.answers = [bad, bad]
    run = find(root, first)
    assert [row["result_id"] for row in run["review"]["matches"]] == [intern]
    # Dropping one bad pick isn't a reason for a second call.
    assert len(first.sent) == 1
    assert any("new-grad role" in problem for problem in run["review"]["dropped"])
    # It can still be worth a look, with its type on the card.
    first.sent.clear()
    first.answers = [
        {
            "verdict": "One fit.",
            "matches": [],
            "also_consider": [
                {"result_id": gtm, "label": "Customer side", "why": "Hardware.", "trade_off": ""}
            ],
            "assessments": [],
        }
    ]
    also = find(root, first)["review"]["also_consider"]
    assert [row["result_id"] for row in also] == [gtm]


# ---------- 3.4 the AI review, its validator and what the model sees ----------


def test_the_review_result_with_matches_and_also_worth_a_look(root):
    probe = find(root, Reviewer([], available=False))
    intern = ids(probe, "Hardware Engineering Intern")
    gtm = ids(probe, "GTM Engineer, New Grad")
    san_diego = ids(probe, "Analog Hardware Intern")
    answer = {
        "matches": [
            {
                "result_id": intern,
                "why": "Hands-on analog circuits work, paid $34 per hour.",
                "uses": ["Bench Synth"],
            }
        ],
        "also_consider": [
            {
                "result_id": san_diego,
                "label": "Outside LA, but strong hardware fit",
                "why": "Analog hardware in San Diego.",
                "trade_off": "It's in San Diego.",
            },
            {
                "result_id": gtm,
                "label": "New grad, different field",
                "why": "Customer-facing work at a hardware company.",
                "trade_off": "A full-time new-grad role, not an internship.",
            },
        ],
        "assessments": [{"result_id": intern, "assessment": "promising", "reason": "Analog work matches."}],
    }
    reviewer = Reviewer([answer])
    run = find(root, reviewer)
    review = run["review"]
    assert review["mode"] == "ai" and review["model"] == "fake-model" and review["calls"] == 1
    assert review["tokens"] == {"input": 10, "output": 5} and review["fingerprint"]
    assert [row["result_id"] for row in review["matches"]] == [intern]
    assert review["matches"][0]["uses"] == ["Bench Synth"]
    assert [row["label"] for row in review["also_consider"]] == [
        "Outside LA, but strong hardware fit",
        "New grad, different field",
    ]
    # Exploration found San Diego; it can be a match like any other role.
    sent = {row["result_id"]: row for row in reviewer.sent[0][0]["candidates"]}
    assert sent[san_diego]["found_by"] == "exploration" and sent[san_diego]["matchable"]
    # The model gets the request as typed, never the student's name.
    payload = str(reviewer.sent[0][0])
    assert (
        "Avery" not in payload
        and reviewer.sent[0][0]["request"] == "beginner internship I fit the profile for"
    )
    # The exploration searches went out with the description's, through the privacy check.
    queries = run["sources"]["web"]["queries"]
    assert "internship Los Angeles" in queries and "hardware internship California" in queries
    assert any(step["text"].startswith("Searching the web for") for step in run["progress"])


def test_the_validator_keeps_the_four_rules_and_nothing_more():
    pool = [
        _candidate(
            "opp_" + "a" * 16, opening="verified-opening", pay="$30 per hour", metro="Greater Los Angeles"
        ),
        _candidate("opp_" + "b" * 16, opening="closed"),
        _candidate("opp_" + "c" * 16, opening="listed", metro="Greater Los Angeles"),
        _candidate("opp_" + "e" * 16, opening="listed", via="explore-area"),
    ]
    a, b, c, e = (item["id"] for item in pool)
    answer = {
        "verdict": "Two fits.",
        "matches": [
            # Wording the old checks refused: a pay figure, "closed-loop", a place, funding news.
            {"result_id": a, "why": "Closed-loop motor control; the company raised $20 million.", "uses": []},
            {"result_id": b, "why": "Good fit.", "uses": []},
            {
                "result_id": c,
                "why": "Good fit in San Diego, " + "very " * 60 + "much.",
                "uses": ["Secret Project"],
            },
            {"result_id": "opp_" + "d" * 16, "why": "Made up.", "uses": []},
            {"result_id": c, "why": "Twice.", "uses": []},
            # An exploration result can be a match.
            {"result_id": e, "why": "Found by exploring.", "uses": ["Bench Synth"]},
        ],
        "also_consider": [],
        "assessments": [],
    }
    kept, problems = find_review.validate(answer, pool, FILTERS)
    assert [row["result_id"] for row in kept["matches"]] == [a, c, e]
    assert kept["matches"][0]["why"].startswith("Closed-loop motor control")
    # Long text is shortened, and experience that isn't the role's comes out of `uses`, not the pick.
    assert len(kept["matches"][1]["why"]) <= 241 and kept["matches"][1]["uses"] == []
    assert kept["matches"][2]["uses"] == ["Bench Synth"]
    assert kept["verdict"] == "Two fits."
    text = " ".join(problems)
    assert "closed listing" in text and "isn't one of the candidates" in text and "picked twice" in text
    assert "states pay" not in text and "names a place" not in text


def test_a_pick_shows_the_hiring_company_the_ai_read():
    pool = [_candidate("opp_" + letter * 16, opening="listed") for letter in "ab"]
    for result, employer in zip(pool, ("JobSite Engineering", "Bench Labs"), strict=True):
        result["employer"] = employer
    row = {"why": "Fits.", "uses": []}
    answer = {
        "matches": [
            {**row, "result_id": pool[0]["id"], "employer": " Acme  Space Inc"},
            {**row, "result_id": pool[1]["id"], "employer": None},  # The AI couldn't tell.
        ]
    }
    find_review.validate(answer, pool, FILTERS)
    assert [result["employer"] for result in pool] == ["Acme Space Inc", "Bench Labs"]


def test_a_failed_retry_keeps_the_valid_picks_of_the_first_answer():
    pool = [_candidate("opp_" + "a" * 16, opening="listed")]
    a = pool[0]["id"]

    class Flaky:
        def __init__(self, answers):
            self.answers = answers
            self.calls = 0

        def available(self):
            return True

        def review(self, evidence, feedback=None):
            self.calls += 1
            answer = self.answers[self.calls - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer, {"model": "fake-model", "input_tokens": 1, "output_tokens": 1}

    # Unreadable first: one retry, and its answer is used.
    good = {"verdict": "One.", "matches": [{"result_id": a, "why": "Fit.", "uses": []}], "also_consider": []}
    flaky = Flaky([RuntimeError("The AI returned an unreadable result."), good])
    result = find_review.review(pool, FILTERS, flaky, {})
    assert flaky.calls == 2 and [row["result_id"] for row in result["matches"]] == [a]
    # Nothing valid left of a non-empty answer: one retry; when it fails, the first answer stays.
    bad = {"verdict": "Some.", "matches": [{"result_id": "opp_" + "z" * 16, "why": "?", "uses": []}]}
    flaky = Flaky([bad, RuntimeError("timed out")])
    result = find_review.review(pool, FILTERS, flaky, {})
    assert flaky.calls == 2 and result["matches"] == [] and result["verdict"] == "Some."
    # A first answer with valid picks needs no retry.
    flaky = Flaky([good, RuntimeError("never called")])
    assert find_review.review(pool, FILTERS, flaky, {})["matches"] and flaky.calls == 1


def _candidate(identifier, *, opening, pay=None, metro=None, via="description"):
    return {
        "id": identifier,
        "kind": "role",
        "title": "Analog Intern",
        "employer": "Synthetic",
        "opening": opening,
        "via": via,
        "evidence": {"work": {"value": ""}, "location": {"value": "Los Angeles"}},
        "facts": {
            "role_type": "intern",
            "fields": ["hardware"],
            "location": "Los Angeles",
            "metro": metro,
            "remote": False,
            "pay": pay,
            "opening": opening,
            "term": "unknown",
            "experience": ["Bench Synth"],
        },
    }


# ---------- 3.6 without AI, the daily cap, and shared assessments ----------


def test_a_used_up_cap_falls_back_with_a_warning(root):
    save_settings(root, HomeSettings(daily_cap=1))
    probe = find(root, Reviewer([], available=False))
    intern = ids(probe, "Hardware Engineering Intern")
    answer = {
        "matches": [{"result_id": intern, "why": "Analog work.", "uses": []}],
        "also_consider": [],
        "assessments": [],
    }
    reviewer = Reviewer([answer])
    assert find(root, reviewer)["review"]["mode"] == "ai"
    # The one review used today's cap of one, so the next Find has no AI and says so.
    capped = find(root, reviewer)
    assert capped["review"]["mode"] == "no-ai" and capped["review"]["status"] == "limit"
    assert capped["review"]["warning"] is True and "AI features won't work" in capped["review"]["line"]
    assert capped["review"]["also_consider"] == []
    assert len(reviewer.sent) == 1
    save_settings(root, HomeSettings(auto_evaluate=False))
    off = find(root, reviewer)
    assert off["review"]["status"] == "off" and "off in Settings" in off["review"]["line"]


def test_find_assessments_are_shared_with_home(root):
    collected = {
        "opportunity_id": "opp_" + "e" * 16,
        "title": "Analog Hardware Intern",
        "organization": "Collected Co",
        "location_text": "Pasadena, CA",
        "engagement_type": "internship",
        "requirements_text": "Analog circuits.",
        "active": True,
    }
    corpus = Corpus(roles=[collected])
    answer = {
        "matches": [
            {"result_id": collected["opportunity_id"], "why": "Analog circuits in Pasadena.", "uses": []}
        ],
        "also_consider": [],
        "assessments": [
            {"result_id": collected["opportunity_id"], "assessment": "promising", "reason": "Analog."}
        ],
    }
    run = find(root, Reviewer([answer]), mode="local", corpus=corpus)
    assert run["review"]["matches"][0]["result_id"] == collected["opportunity_id"]
    key = auto_evaluation.fingerprint(collected, PROFILE)
    ledger = auto_evaluation.with_find(auto_evaluation.evaluations(root), root)
    assert ledger["find"][collected["opportunity_id"]][key] == {
        "assessment": "promising",
        "reason": "Analog.",
    }
    # A second review is told about the earlier assessment instead of starting from nothing.
    again = Reviewer([answer])
    find(root, again, mode="local", corpus=corpus)
    (row,) = again.sent[0][0]["candidates"]
    assert row["earlier_assessment"]["assessment"] == "promising"
    assert (
        auto_evaluation.used_today(
            root, auto_evaluation.datetime.now(auto_evaluation.UTC).astimezone().date().isoformat()
        )
        == 2
    )


# ---------- 4.3 the web search key ----------


def test_the_key_comes_from_settings_unless_the_environment_overrides_it(root, monkeypatch):
    from opportunity_discovery import search_key

    saved: dict = {}

    class Store:
        def __init__(self, _root):
            pass

        def read(self, name):
            return saved.get(name, {})

        def write(self, name, record):
            saved[name] = record

        def delete(self, name):
            saved.pop(name, None)

        def lock(self):
            import contextlib

            return contextlib.nullcontext()

    monkeypatch.setattr(search_key, "_store", Store)
    monkeypatch.delenv(web_search.ENV_KEY, raising=False)
    assert web_search.settings(root)["configured"] is False
    search_key.save_key(root, "saved-key-123")
    assert (
        web_search.settings(root)["key_source"] == "settings"
        and search_key.search_key(root) == "saved-key-123"
    )
    monkeypatch.setenv(web_search.ENV_KEY, "env-key-456")
    assert (
        search_key.search_key(root) == "env-key-456"
        and web_search.settings(root)["key_source"] == "environment"
    )
    monkeypatch.delenv(web_search.ENV_KEY)
    sent = []

    def transport(url, headers, body, timeout):
        sent.append((headers, body))
        return 200, {"results": []}

    assert web_search.test_key(root, transport) == {"ok": True, "message": "The key works."}
    assert sent[0][1]["query"] == web_search.TEST_QUERY and sent[0][0]["x-api-key"] == "saved-key-123"
    assert web_search.test_key(root, lambda *args: (401, {}))["ok"] is False
    search_key.remove_key(root)
    assert web_search.settings(root)["configured"] is False
    with pytest.raises(Exception, match="valid Exa API key"):
        search_key.save_key(root, "has space")
    # The key never lands in the workspace.
    assert not any(
        "saved-key-123" in path.read_text(errors="ignore") for path in root.rglob("*") if path.is_file()
    )
