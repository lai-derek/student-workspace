"""Official-page checks of collected leads: job-site endpoints first, then the recorded page."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
from student_workspace.agent import ToolContext
from student_workspace.agent.posting import split_html
from student_workspace.agent.privacy import clean_text
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import agent, official, single
from opportunity_discovery.http_client import Fetcher
from opportunity_discovery.models import SourceSpec

FIXTURES = Path(__file__).parent / "fixtures" / "official"
ASHBY_ID = "3f1c2b4a-5d6e-4f70-8a9b-0c1d2e3f4a5b"
ASHBY_PAGE = f"https://jobs.ashbyhq.com/acmerobotics/{ASHBY_ID}"
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/acmerobotics"
GREENHOUSE_PAGE = "https://boards.greenhouse.io/acmesilicon/jobs/5001"
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/acmesilicon/jobs/5001"
COMPANY_PAGE = "https://www.acme-trading.example/hr/job?gh_jid=5001"
COMPANY_API = "https://boards-api.greenhouse.io/v1/boards/acmetrading/jobs/5001"
SOURCES = {
    "acme-trading-greenhouse": SourceSpec(
        source_id="acme-trading-greenhouse",
        display_name="Acme Trading",
        organization="Acme Trading",
        adapter="greenhouse",
        endpoint_config={"board": "acmetrading"},
    )
}


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def page(name: str) -> tuple[int, str, str]:
    return 200, fixture(name), "text/html; charset=utf-8"


def data(name: str) -> tuple[int, str, str]:
    return 200, fixture(name), "application/json"


@pytest.fixture
def public_dns(monkeypatch):
    """Every name resolves to one public address, so no test reaches the network."""

    def resolve(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


@pytest.fixture
def site(engine_config, public_dns):
    """A Fetcher whose network is a table of URL -> response; records every request."""
    engine_config.fetch.max_retries = 0
    engine_config.fetch.per_domain_min_interval_seconds = 0
    routes: dict[str, Any] = {}
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        status, body, kind = routes.get(url, (404, "", "text/plain"))
        if status in (301, 302):
            return httpx.Response(status, headers={"Location": body})
        return httpx.Response(status, text=body, headers={"content-type": kind})

    fetcher = Fetcher(engine_config)
    fetcher.client.close()
    fetcher.client = httpx.Client(transport=httpx.MockTransport(respond))
    fetcher.routes = routes  # type: ignore[attr-defined]
    fetcher.calls = calls  # type: ignore[attr-defined]
    yield fetcher
    fetcher.close()


def pages(fetcher: Fetcher) -> list[str]:
    return [url for url in fetcher.calls if not url.endswith("/robots.txt")]  # type: ignore[attr-defined]


def lead(url: str, title: str, **fields: Any) -> dict[str, Any]:
    return {
        "opportunity_id": "opp_" + "1" * 32,
        "title": title,
        "canonical_url": url,
        "application_url": None,
        "description_excerpt": "Synthetic collected excerpt about the role.",
        "provenance": [],
        **fields,
    }


# ---------- redirects: the same registrable domain only ----------


def test_greenhouse_boards_redirect_to_job_boards_is_the_same_site(site):
    moved = "https://job-boards.greenhouse.io/acmesilicon/jobs/5001"
    site.routes.update({GREENHOUSE_PAGE: (301, moved, ""), moved: page("posting_page.html")})
    visible, _hidden, final = official.fetch_page(site, GREENHOUSE_PAGE)
    assert final == moved and "RTL design" in visible


def test_a_move_between_one_company_s_subdomains_is_allowed(site):
    start, moved = "https://careers.acme.example/jobs/9", "https://jobs.acme.example/jobs/9"
    site.routes.update({start: (302, moved, ""), moved: page("posting_page.html")})
    assert official.fetch_page(site, start)[2] == moved


def test_a_redirect_to_another_site_is_blocked_before_it_is_requested(site):
    start = "https://careers.acme.example/jobs/9"
    site.routes[start] = (302, "https://listings.aggregator.example/acme/9", "")
    with pytest.raises(WorkspaceStateError, match=r"redirects to another site: aggregator\.example"):
        official.fetch_page(site, start)
    assert pages(site) == [start]


def test_the_public_suffix_list_separates_sites_on_shared_hosting(site):
    start = "https://acme.github.io/jobs/9"
    site.routes[start] = (302, "https://other.github.io/jobs/9", "")
    with pytest.raises(WorkspaceStateError, match=r"another site: other\.github\.io"):
        official.fetch_page(site, start)
    assert official.site("job-boards.greenhouse.io") == official.site("boards.greenhouse.io")
    assert official.site("careers.acme.co.uk") == "acme.co.uk"
    assert official.site("93.184.215.14") == "93.184.215.14"


# From an https page, "https:///jobs/9" resolves to the same host; "http:///jobs/9" stays host-less.
@pytest.mark.parametrize("location", ["mailto:jobs@acme.example", "http:///jobs/9"])
def test_a_redirect_to_a_non_web_address_says_so(site, location):
    start = "https://careers.acme.example/jobs/9"
    site.routes[start] = (302, location, "")
    with pytest.raises(WorkspaceStateError, match="isn't a web page"):
        official.fetch_page(site, start)
    assert pages(site) == [start]


def test_a_same_site_redirect_to_sign_in_is_still_blocked(site):
    start = "https://careers.acme.example/jobs/9"
    site.routes[start] = (302, "https://accounts.acme.example/login?next=/jobs/9", "")
    with pytest.raises(WorkspaceStateError, match="requires sign-in"):
        official.fetch_page(site, start)
    assert pages(site) == [start]


def test_a_redirect_to_another_page_on_the_site_is_read_for_the_reader_to_judge(site):
    # Whether the text is this posting, or shows it closed, is the reader's call
    # (supports_current_opportunity, availability), not a URL or title heuristic.
    front = "https://job-boards.greenhouse.io/acmesilicon?error=true"
    site.routes.update({GREENHOUSE_PAGE: (301, front, ""), front: page("other_posting_page.html")})
    visible, _hidden, final = official.fetch_page(site, GREENHOUSE_PAGE)
    assert final == front and visible.strip()


# ---------- job sites through their own endpoints ----------


def test_a_script_only_ashby_page_is_read_through_ashby(site):
    site.routes.update({ASHBY_PAGE: page("ashby_script_page.html"), ASHBY_API: data("ashby_board.json")})
    reading = official.check_lead(site, lead(ASHBY_PAGE, "Robotics Perception Intern"), {})
    assert reading.source == "job site" and reading.url == ASHBY_PAGE
    assert "Robotics Perception Intern" in reading.visible and "SLAM" in reading.visible
    assert pages(site) == [ASHBY_API]


def test_a_company_page_shell_is_read_through_the_collected_source_board(site):
    site.routes.update(
        {COMPANY_PAGE: page("company_shell.html"), COMPANY_API: data("greenhouse_job_escaped.json")}
    )
    collected = lead(
        COMPANY_PAGE,
        "Quantitative Research Intern",
        provider="greenhouse",
        provider_req_id="5001",
        provenance=[{"source_id": "aggregator-list"}, {"source_id": "acme-trading-greenhouse"}],
    )
    reading = official.check_lead(site, collected, SOURCES)
    assert reading.source == "job site" and pages(site) == [COMPANY_API]
    assert "Build pricing models" in reading.visible and "Chicago, IL" in reading.visible
    assert "hidden instruction" not in reading.visible and "hidden instruction" in reading.hidden
    # The board never comes from the page or the domain: without the collected source,
    # only the shell is read, and the reader judges that it doesn't show the posting.
    shell = official.check_lead(site, collected, {})
    assert shell.source == "official page" and "Build pricing models" not in shell.visible
    assert pages(site)[-1] == COMPANY_PAGE and COMPANY_API not in pages(site)[1:]


def test_a_requisition_that_differs_from_the_collected_one_uses_no_board(site):
    collected = lead(COMPANY_PAGE, "Quantitative Research Intern", provider_req_id="7777")
    collected["provenance"] = [{"source_id": "acme-trading-greenhouse"}]
    assert official.job_site_link(collected, COMPANY_PAGE, SOURCES) is None


def test_a_failed_job_site_read_falls_back_to_the_page(site):
    site.routes.update({GREENHOUSE_API: (503, "", "text/plain"), GREENHOUSE_PAGE: page("posting_page.html")})
    reading = official.check_lead(site, lead(GREENHOUSE_PAGE, "FPGA Design Intern"), {})
    assert reading.source == "official page" and pages(site) == [GREENHOUSE_API, GREENHOUSE_PAGE]


# ---------- the check tool: by ID, and what a failed check gives the student ----------


def tool_context(tmp_path: Path, fetcher: Fetcher, candidate: dict[str, Any], monkeypatch) -> ToolContext:
    def denied(*args: Any) -> Any:
        raise AssertionError("not used")

    monkeypatch.setattr(agent, "_candidate", lambda ctx, identifier: ({"generation_id": "a" * 64}, candidate))
    return ToolContext(
        root=tmp_path,
        focus=None,
        mark_untrusted=lambda: None,
        propose_file=denied,
        propose_record=denied,
        clean_text=clean_text,
        save_draft=denied,
        propose_link=denied,
        propose_application=denied,
        read_public_posting=lambda visible, hidden: {"read": visible, "hidden_chars": len(hidden)},
        on_close=lambda callback: None,
        scratch={"official_fetcher": fetcher, "official_sources": SOURCES},
    )


def check(ctx: ToolContext, candidate: dict[str, Any]) -> dict[str, Any]:
    return agent._check(ctx, {"opportunity_id": candidate["opportunity_id"]})


def test_a_job_site_answer_goes_to_the_tool_less_reader(site, tmp_path, monkeypatch):
    site.routes.update({ASHBY_PAGE: page("ashby_script_page.html"), ASHBY_API: data("ashby_board.json")})
    candidate = lead(ASHBY_PAGE, "Robotics Perception Intern")
    result = check(tool_context(tmp_path, site, candidate, monkeypatch), candidate)
    assert result["status"] == "checked" and result["read_from"] == "job site"
    assert "SLAM" in result["read"]


def test_a_failed_check_offers_the_unconfirmed_excerpt_and_the_link(site, tmp_path, monkeypatch):
    site.routes.update({GREENHOUSE_API: (500, "", "text/plain"), GREENHOUSE_PAGE: (503, "", "text/plain")})
    candidate = lead(GREENHOUSE_PAGE, "FPGA Design Intern")
    result = check(tool_context(tmp_path, site, candidate, monkeypatch), candidate)
    assert result["status"] == "couldn't check" and "may_be_closed" not in result
    assert "did not return a readable page" in result["message"]
    assert "job site's own listing" in result["message"]
    assert result["collected_excerpt"] == candidate["description_excerpt"]
    assert result["collected_excerpt_note"] == official.UNCONFIRMED
    assert result["link"] == GREENHOUSE_PAGE and "Read a posting" in result["student_options"]


def test_a_missing_posting_may_be_closed_but_is_only_a_failed_check(site, tmp_path, monkeypatch):
    candidate = lead(GREENHOUSE_PAGE, "FPGA Design Intern")
    result = check(tool_context(tmp_path, site, candidate, monkeypatch), candidate)
    assert result["status"] == "couldn't check" and result["may_be_closed"] is True
    assert "may be closed" in result["message"]
    assert pages(site) == [GREENHOUSE_API, GREENHOUSE_PAGE]


def test_a_link_redaction_would_change_is_not_given(site, tmp_path, monkeypatch):
    url = "https://careers.acme.example/jobs?ref=someone@example.com"
    candidate = lead(url, "FPGA Design Intern")
    result = check(tool_context(tmp_path, site, candidate, monkeypatch), candidate)
    assert "link" not in result and "Opportunities" in result["student_options"]


def test_a_job_id_that_looks_like_a_phone_number_keeps_its_link(site, tmp_path, monkeypatch):
    url = "https://careers.acme.example/jobs?gh_jid=4567890123"
    candidate = lead(url, "FPGA Design Intern")
    result = check(tool_context(tmp_path, site, candidate, monkeypatch), candidate)
    assert result["link"] == url


@pytest.mark.parametrize(
    ("provider", "job"),
    [
        ("greenhouse", {"title": "FPGA Design Intern", "location": "Remote", "content": "<p>Verilog</p>"}),
        ("lever", {"text": "FPGA Design Intern", "categories": "Remote", "lists": "none"}),
        ("smartrecruiters", {"name": "FPGA Design Intern", "location": [], "jobAd": {"sections": []}}),
        ("smartrecruiters", {"name": "FPGA Design Intern", "jobAd": "text"}),
    ],
)
def test_a_job_site_answer_of_an_unexpected_shape_is_read_not_an_error(provider, job):
    assert "FPGA Design Intern" in split_html(single.posting_html(provider, job))[0]
