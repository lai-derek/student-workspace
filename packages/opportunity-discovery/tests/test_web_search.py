"""Bounded public web search (D2) against recorded synthetic provider responses only.

A fixture pass proves adapter behavior, not live discovery.
"""

import json
from pathlib import Path

import pytest
from student_workspace import reusable_facts

from opportunity_discovery import finder, web_search
from opportunity_discovery.finder import Filters, SearchRequest
from opportunity_discovery.web_search import Page, SearchStop
from tests.test_finder import corpus
from tests.test_review import make_workspace

RECORDED = json.loads((Path(__file__).parent / "fixtures/finder/exa_recorded.json").read_text("utf-8"))
FILTERS = Filters(location="Los Angeles", interests=["analog", "oscillator"], kinds=["role", "company"])
TEXT = "Find me a hands-on engineering role near Los Angeles this summer, my name is Avery Example."


class Recorded:
    """Answers like the provider did in the recording, and keeps every payload it was sent."""

    def __init__(self, fail: dict | None = None) -> None:
        self.sent: list[tuple[str, dict, dict]] = []
        self.fail = fail or {}

    def __call__(self, url, headers, body, timeout):
        self.sent.append((url, headers, body))
        kind = "search" if url == web_search.SEARCH_URL else "contents"
        failure = self.fail.get(kind)
        if failure == "timeout":
            raise SearchStop("timeout", "Web search took too long to answer.")
        if isinstance(failure, int):
            return failure, {"error": "synthetic"}
        if kind == "search":
            if failure == "empty":
                return 200, {"requestId": "synthetic-empty", "results": []}
            entry = next((item for item in RECORDED["search"] if item["match"] in body["query"]), None)
            return 200, entry["body"] if entry else {"results": []}
        return 200, {
            "results": [
                {"url": url, "text": RECORDED["contents"][url]}
                for url in body["urls"]
                if url in RECORDED["contents"]
            ]
        }


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setenv(web_search.ENV_KEY, "synthetic-key-not-real")
    web_search.set_external_search(root, True)
    reusable_facts.correct(root, "given_name", "Avery")
    reusable_facts.correct(root, "family_name", "Example")
    return root


def search(root, transport, *, filters=FILTERS, text=TEXT, reader=None):
    request = SearchRequest(text=text, filters=filters, mode="combined")
    return web_search.run_search(root, request, corpus=corpus(), transport=transport, reader=reader)


def test_off_and_unconfigured_keep_local_results(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    transport = Recorded()
    web_search.set_external_search(root, False)
    run = search(root, transport)
    assert run["sources"]["web"]["status"] == "off" and run["status"] == "done"
    assert {result["employer"] for result in run["results"]} >= {"Example Circuits"}
    web_search.set_external_search(root, True)
    monkeypatch.delenv(web_search.ENV_KEY, raising=False)
    run = search(root, transport)
    assert run["sources"]["web"]["status"] == "not_configured"
    assert "Settings → Web search" in run["sources"]["web"]["detail"]
    assert transport.sent == []


def test_finds_companies_beyond_the_boards_and_verifies_only_official_openings(root):
    transport = Recorded()
    run = search(root, transport)
    web = run["sources"]["web"]
    assert web["status"] == "ok" and run["status"] == "done"
    by_name = {result["employer"]: result for result in run["results"] if result["kind"] == "company"}
    bench = by_name["Bench Filter Co"]
    assert bench["opening"] == "verified-opening"
    assert bench["contact"] == {
        "email": "careers@bench-filter.invalid",
        "source": "https://bench-filter.invalid/careers",
    }
    assert bench["evidence"]["size"]["value"] == "12 employees"
    garden = by_name["Signal Garden"]
    assert garden["opening"] == "no-opening-found" and garden["evidence"]["size"]["value"] == "unknown"
    (role,) = [r for r in run["results"] if r["kind"] == "role" and r["origin"] == "web"]
    assert (
        role["title"] == "Analog Test Intern"
        and role["official_url"] == "https://bench-filter.invalid/careers"
    )
    assert role["pay"] is None and role["opening"] == "verified-opening"
    # The board role a search hit repeated is one result, and the gated site was never read.
    assert run["duplicates"] >= 1
    assert sum(r["employer"] == "Example Circuits" for r in run["results"] if r["kind"] == "role") == 1
    # "Analog Hardware Intern - Example Circuits" names the employer second; the role isn't the company.
    assert "Example Circuits" in {r["employer"] for r in run["results"] if r["kind"] == "company"}
    assert "Analog Hardware Intern" not in {r["employer"] for r in run["results"]}
    assert all(
        "linkedin" not in str(body) or url == web_search.SEARCH_URL for url, _h, body in transport.sent
    )
    # Searched pages are explicit picks: no blog post, at most the chosen kinds.
    read = [url for url, _h, body in transport.sent if url == web_search.CONTENTS_URL for url in body["urls"]]
    assert "https://bench-filter.invalid/blog/post-1" not in read
    # Public facts and private matches are stored apart.
    public = finder.public_facts(root)["companies"][bench["id"]]
    assert "fit" not in public and "analog" not in json.dumps(public.get("matched", ""))
    assert run["usage"]["searches"] == len(web["queries"]) == 4 and run["usage"]["calls"] <= 100


def test_outbound_payloads_carry_no_private_data(root):
    transport = Recorded()
    search(root, transport)
    assert transport.sent
    for _url, headers, body in transport.sent:
        text = json.dumps(body)
        assert "Avery" not in text and "Example" not in text.replace("example-circuits", "")
        assert "my name" not in text and "hands-on engineering role" not in text
        assert headers["x-api-key"] == "synthetic-key-not-real"
    queries = [body["query"] for url, _h, body in transport.sent if url == web_search.SEARCH_URL]
    assert queries == web_search.build_queries(FILTERS, finder.Limits())
    # A keyword that is the student's name is refused before anything is sent.
    blocked = Recorded()
    run = search(root, blocked, filters=FILTERS.model_copy(update={"interests": ["Avery"]}))
    assert blocked.sent == [] and run["sources"]["web"]["status"] == "blocked"
    assert web_search.coarse_place("12 Synthetic Street, Los Angeles") is None


@pytest.mark.parametrize(
    ("failure", "status"),
    [({"search": 429}, "rate_limited"), ({"search": "timeout"}, "timeout"), ({"search": 503}, "failed")],
)
def test_provider_failures_never_become_empty_answers(root, failure, status):
    run = search(root, Recorded(failure))
    assert run["sources"]["web"]["status"] == status and run["status"] == "partial"
    assert any(result["employer"] == "Example Circuits" for result in run["results"])
    assert run["explanation"] is None


def test_valid_empty_success_is_reported_as_empty(root):
    run = search(
        root, Recorded({"search": "empty"}), filters=Filters(location="Seattle", interests=["photonics"])
    )
    assert run["sources"]["web"]["status"] == "empty" and run["status"] == "done"
    assert run["results"] == [] and "Web search found nothing" in run["explanation"]


def test_failed_reread_keeps_last_success_marked_stale_and_new_openings_are_recognized(root):
    first = search(root, Recorded())
    bench_id = next(r["id"] for r in first["results"] if r["employer"] == "Bench Filter Co")
    assert not any(result.get("new") for result in first["results"])
    second = search(root, Recorded({"contents": 503}))
    bench = next(r for r in second["results"] if r["id"] == bench_id)
    assert bench["opening"] == "verified-opening"  # the failed read closed nothing
    assert finder.public_facts(root)["companies"][bench_id]["stale_since"]
    # A new requisition at a company seen before is marked new; the known one is not.
    original = RECORDED["contents"]["https://bench-filter.invalid/careers"]
    RECORDED["contents"]["https://bench-filter.invalid/careers"] = original.replace(
        "Analog Test Intern", "Analog Test Intern\nPower Electronics Intern"
    )
    try:
        third = search(root, Recorded())
    finally:
        RECORDED["contents"]["https://bench-filter.invalid/careers"] = original
    new = {r["title"] for r in third["results"] if r.get("new")}
    assert new == {"Power Electronics Intern"}


def test_cancel_and_limits(root):
    request = SearchRequest(filters=FILTERS, mode="combined")
    run = finder.run_local(root, request, corpus=corpus())
    finder.cancel(root, run["id"])
    transport = Recorded()
    run = web_search.run_search(root, request, transport=transport, run=run)
    assert run["status"] == "cancelled" and transport.sent == []
    limited = SearchRequest(filters=FILTERS, mode="combined", limits=finder.Limits(searches=1, companies=1))
    transport = Recorded()
    run = web_search.run_search(root, limited, corpus=corpus(), transport=transport)
    assert run["usage"]["searches"] == 1 and run["sources"]["web"]["companies_read"] == 1
    with pytest.raises(ValueError):
        finder.Limits(searches=16)
    estimate = web_search.estimate(FILTERS, finder.Limits())
    assert estimate["price"] is None and "Avery" not in json.dumps(estimate)


def test_manual_company_url_entry(root):
    pages = {
        "https://quiet-shop.invalid/": "<html><body><h1>Quiet Shop</h1>"
        "<p>Analog pedal kits in Los Angeles.</p><a href='/careers'>Careers</a><a href='https://www.linkedin.com/x'>in</a></body></html>",
        "https://quiet-shop.invalid/careers": "<html><body><p>No openings at the moment.</p></body></html>",
    }

    def reader(url):
        if url not in pages:
            return Page(url, "failed", reason="synthetic failure")
        return web_search.page_from_html(url, pages[url])

    found = web_search.add_company_url(root, "https://quiet-shop.invalid/", FILTERS, reader)
    company = found["company"]
    assert company["employer"] == "Quiet Shop" and company["opening"] == "no-opening-found"
    assert found["roles"] == []
    with pytest.raises(Exception, match="sign-in"):
        web_search.add_company_url(root, "https://www.linkedin.com/company/x", FILTERS, reader)
    unreadable = web_search.add_company_url(root, "https://gone.invalid/", FILTERS, reader)
    assert unreadable["company"]["opening"] == "unknown"


CAREERS = json.loads((Path(__file__).parent / "fixtures/finder/careers_pages.json").read_text("utf-8"))


def careers_page(name):
    page = web_search.page_from_html(CAREERS[name]["url"], CAREERS[name]["html"])
    page.kind = "careers"
    return page


def test_team_headings_are_never_openings():
    page = careers_page("team_headings")
    assert web_search.roles_on(page) == []
    for heading in (
        "Our Engineering Team",
        "Engineering",
        "Research and Development",
        "Life as an Intern",
        "Join our engineering team",
        "Meet the Test Engineers",
    ):
        assert not web_search.role_title(heading), heading
    facts = web_search.company_facts("Heading Only", "https://heading-only.invalid/", [page], FILTERS)
    assert facts["opening"] == "no-opening-found" and facts["roles"] == []


def test_a_bare_title_is_only_a_possible_opening():
    page = careers_page("bare_title")
    (role,) = web_search.roles_on(page)
    assert role["title"] == "Hardware Test Engineer" and role["evidence"] is None
    facts = web_search.company_facts("Bare Title", "https://bare-title.invalid/", [page], FILTERS)
    assert facts["opening"] == "unknown" and facts["roles"] == []
    assert facts["possible_roles"] == ["Hardware Test Engineer"]
    result = finder.company_result(facts, origin="web")
    from opportunity_discovery.fit import explain

    opening = next(i for i in explain(result, FILTERS, None, [])["items"] if i["requirement"] == "Open roles")
    assert "Check the page" in opening["posting_evidence"]


def test_a_real_posting_with_its_own_link_stays_verified():
    page = careers_page("real_posting")
    (role,) = web_search.roles_on(page)
    assert role == {
        "title": "Analog Design Intern",
        # The careers page doesn't name another employer for it.
        "employer": None,
        "url": "https://boards.greenhouse.io/realposting/jobs/4000123",
        "page": "https://real-posting.invalid/careers",
        "evidence": "job-board",
        "requisition": None,
        "closed": False,
        # The role's own lines state its place, which becomes the role's location.
        "location": "Los Angeles, CA",
        "pay": None,
    }
    facts = web_search.company_facts("Real Posting", "https://real-posting.invalid/", [page], FILTERS)
    assert facts["opening"] == "verified-opening"
    (result,) = web_search.web_roles(facts)
    assert result["official_url"] == "https://boards.greenhouse.io/realposting/jobs/4000123"
    text = web_search.page_from_text(
        "https://x.invalid/careers",
        "Careers\n[Bench Tech Intern](https://x.invalid/jobs/bench-tech-intern)",
        "careers",
    )
    assert web_search.roles_on(text)[0]["evidence"] == "posting-link"


def test_a_page_that_says_no_openings_never_verifies_one():
    page = careers_page("no_openings_stated")
    assert web_search.roles_on(page) == []
    facts = web_search.company_facts("No Openings", "https://no-openings.invalid/", [page], FILTERS)
    assert facts["opening"] == "no-opening-found" and facts["opening_reason"] == "no-openings-stated"
    assert facts["roles"] == [] and web_search.web_roles(facts) == []
    result = finder.company_result(facts, origin="web")
    from opportunity_discovery.fit import explain

    opening = next(i for i in explain(result, FILTERS, None, [])["items"] if i["requirement"] == "Open roles")
    assert opening["posting_evidence"] == web_search.OPENING_REASONS["no-openings-stated"]


def test_closed_inaccessible_and_unchecked_are_told_apart():
    closed = web_search.company_facts(
        "Closed Role", "https://closed-role.invalid/", [careers_page("closed_role")], FILTERS
    )
    assert closed["opening"] == "no-opening-found" and closed["opening_reason"] == "closed-only"
    assert closed["roles"] == [] and closed["closed_roles"][0]["title"] == "Analog Test Intern"
    blocked = Page("https://blocked.invalid/careers", "failed", reason="status 403", kind="careers")
    home = web_search.page_from_html("https://blocked.invalid/", "<p>Analog boards.</p>")
    inaccessible = web_search.company_facts("Blocked", "https://blocked.invalid/", [home, blocked], FILTERS)
    assert inaccessible["opening"] == "unknown" and inaccessible["opening_reason"] == "inaccessible"
    nothing = web_search.company_facts("Nothing", "https://nothing.invalid/", [], FILTERS)
    assert nothing["opening"] == "unknown" and nothing["opening_reason"] == "not-checked"
    # "Closes March 1" is a deadline, not a closed role.
    page = web_search.page_from_text(
        "https://deadline.invalid/careers",
        "Careers\n[Bench Tech Intern](https://deadline.invalid/jobs/bench-tech-intern)\n"
        "Applications closes March 1",
        "careers",
    )
    assert web_search.roles_on(page)[0]["closed"] is False


def test_two_requisitions_with_one_title_stay_two_roles():
    linked = web_search.company_facts(
        "Two Links", "https://two-links.invalid/", [careers_page("two_links")], FILTERS
    )
    assert [role["url"] for role in linked["roles"]] == [
        "https://jobs.lever.co/twolinks/a1b2c3",
        "https://jobs.lever.co/twolinks/d4e5f6",
    ]
    assert len({result["id"] for result in web_search.web_roles(linked)}) == 2
    listed = web_search.company_facts(
        "Two Reqs", "https://two-reqs.invalid/", [careers_page("two_reqs")], FILTERS
    )
    assert [role["requisition"] for role in listed["roles"]] == ["HW-1041", "HW-1042"]
    assert len({result["id"] for result in web_search.web_roles(listed)}) == 2
    # The same page read twice gives the same IDs, so dismissals and saves survive.
    again = web_search.company_facts(
        "Two Reqs", "https://two-reqs.invalid/", [careers_page("two_reqs")], FILTERS
    )
    assert [r["id"] for r in web_search.web_roles(again)] == [r["id"] for r in web_search.web_roles(listed)]


def test_company_wide_pay_is_not_copied_to_each_role():
    facts = web_search.company_facts(
        "Company Pay", "https://company-pay.invalid/", [careers_page("company_pay")], FILTERS
    )
    roles = web_search.web_roles(facts)
    assert len(roles) == 2 and all(role["pay"] is None for role in roles)


def test_a_stale_role_never_upgrades_a_listed_or_closed_one():
    local = [
        {"id": "r1", "kind": "role", "official_url": "https://x.invalid/jobs/one", "opening": "listed"},
        {"id": "r2", "kind": "role", "official_url": "https://x.invalid/jobs/two", "opening": "closed"},
    ]
    web = [
        {
            "id": "w1",
            "kind": "role",
            "official_url": "https://x.invalid/jobs/one",
            "opening": "verified-opening",
            "stale_since": "2026-12-01T00:00:00Z",
            "source_url": "https://x.invalid/careers",
        },
        {
            "id": "w2",
            "kind": "role",
            "official_url": "https://x.invalid/jobs/two",
            "opening": "verified-opening",
            "stale_since": None,
            "source_url": "https://x.invalid/careers",
        },
    ]
    merged, duplicates = web_search.merge(local, web)
    by_id = {result["id"]: result for result in merged}
    assert duplicates == 2 and by_id["r1"]["opening"] == "listed" and by_id["r2"]["opening"] == "closed"


def test_role_requirements_come_only_from_the_roles_own_posting(root):
    facts = web_search.company_facts(
        "Company Pay", "https://company-pay.invalid/", [careers_page("company_pay")], FILTERS
    )
    posting = facts["roles"][0]["url"]
    sent = []

    def transport(url, headers, body, timeout):
        sent.append(body)
        return 200, {
            "results": [
                {
                    "url": posting,
                    "text": "Firmware Intern\nAbout us: we use Python.\nQualifications:\nC and Git",
                },
                {"url": facts["roles"][1]["url"], "text": "Layout Intern\nWe love Python and KiCad."},
            ]
        }

    meter = web_search.Meter(finder.Limits())
    web_search._read_postings(
        root, facts, meter=meter, transport=transport, headers={}, markers=[], limits=finder.Limits()
    )
    assert meter.usage()["pages"] == 1 and len(sent) == 1
    first, second = web_search.web_roles(facts)
    assert (
        first["requirements_text"].startswith("Qualifications:")
        and "Python" not in first["requirements_text"]
    )
    assert second["requirements_text"] == ""  # no qualifications section: missing, never inferred


def test_closed_loop_work_is_not_a_closed_role():
    page = web_search.page_from_text(
        "https://loop.invalid/careers",
        "Careers\n[Controls Intern](https://loop.invalid/jobs/controls-intern)\n"
        "Closed-loop motor control lab",
        "careers",
    )
    assert web_search.roles_on(page)[0]["closed"] is False


def lever(text):
    return Page("https://jobs.lever.co/example", "ok", text, kind="careers")


@pytest.mark.parametrize(
    ("text", "closed"),
    [
        ("Software Engineer\nClosed", {"Software Engineer": True}),
        ("Careers\nSoftware Engineer\nOpen until filled", {"Software Engineer": False}),
        (
            "Careers\nSoftware Engineer\nHardware Engineer\nClosed",
            {"Software Engineer": False, "Hardware Engineer": True},
        ),
        ("Careers\nTest Engineer\nThis position has been filled", {"Test Engineer": True}),
        ("Careers\nTest Engineer\nApply until filled · Pasadena", {"Test Engineer": False}),
    ],
)
def test_each_role_gets_its_own_status(text, closed):
    roles = web_search.roles_on(lever(text))
    assert {role["title"]: role["closed"] for role in roles} == closed


def test_company_status_follows_its_own_roles():
    only_closed = web_search.company_facts(
        "Lever Co", "https://example.invalid/", [lever("Software Engineer\nClosed")], FILTERS
    )
    assert only_closed["opening"] == "no-opening-found" and only_closed["opening_reason"] == "closed-only"
    assert only_closed["roles"] == [] and web_search.web_roles(only_closed) == []
    mixed = web_search.company_facts(
        "Lever Co",
        "https://example.invalid/",
        [lever("Careers\nSoftware Engineer\nHardware Engineer\nClosed")],
        FILTERS,
    )
    assert [role["title"] for role in mixed["roles"]] == ["Software Engineer"]
    assert [role["title"] for role in mixed["closed_roles"]] == ["Hardware Engineer"]
    open_until = web_search.company_facts(
        "Lever Co",
        "https://example.invalid/",
        [lever("Careers\nSoftware Engineer\nOpen until filled")],
        FILTERS,
    )
    assert open_until["opening"] == "verified-opening"


def test_requisition_numbers_stay_with_their_own_role():
    text = (
        "Careers\nHardware Intern\nReq ID: HW-1041\nHardware Intern\nClosed\nReq ID: HW-1042\nLayout Intern"
    )
    roles = {(r["title"], r["requisition"]): r["closed"] for r in web_search.roles_on(lever(text))}
    assert roles == {
        ("Hardware Intern", "HW-1041"): False,
        ("Hardware Intern", "HW-1042"): True,
        ("Layout Intern", None): False,
    }
