"""Find cards: each role's title and employer come from its own posting, never from a hiring
board's name or a generic label. Synthetic markup patterns only."""

import json

import pytest

from opportunity_discovery import finder, ideas, web_search
from opportunity_discovery.finder import Filters, SearchRequest
from tests.test_review import make_workspace

FILTERS = Filters(location="Los Angeles", interests=["hardware"], kinds=["role", "company"])
FILLER = "Builds bench hardware and test fixtures for analog labs. " * 6


def hit(url, title, text):
    return {"url": url, "title": title, "text": text + "\n" + FILLER, "extras": {"links": []}}


class Board:
    """A search provider whose results are hosted board postings and an employer's own page."""

    def __init__(self, results):
        self.results = results
        self.sent: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.sent.append(body)
        if url == web_search.SEARCH_URL:
            return 200, {"results": self.results}
        return 200, {"results": []}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv(web_search.ENV_KEY, "synthetic-key-not-real")
    root = make_workspace(tmp_path)
    web_search.set_external_search(root, True)
    return root


def find(root, results):
    request = SearchRequest(text="hardware internship near LA", filters=FILTERS, mode="combined")
    run = web_search.run_search(root, request, corpus=finder.Corpus(), transport=Board(results))
    return [result for result in run["results"] if result.get("origin") == "web"]


FORGE = "https://job-boards.greenhouse.io/syntheticforge/jobs/5550001"
ORBIT = "https://synthetic-orbit.invalid/careers/avionics-engineering-internship"
QUIET = "https://job-boards.greenhouse.io/quietco/jobs/7770001"


def test_a_board_posting_takes_its_title_and_employer_from_the_posting_not_the_board(root):
    found = find(
        root,
        [
            hit(
                FORGE,
                "Job Application for Hardware Engineering Intern, Summer 2027 at Synthetic Forge",
                "# Job Application for Hardware Engineering Intern, Summer 2027 at Synthetic Forge\n"
                "Location: Los Angeles, CA\nApply for this job",
            ),
            # A second employer on the same board stays its own company.
            hit(QUIET, "Quiet Co - Test Technician", "Test Technician\nLocation: Torrance, CA\nApply"),
        ],
    )
    roles = {result["official_url"]: result for result in found if result["kind"] == "role"}
    forge = roles[FORGE]
    assert forge["title"] == "Hardware Engineering Intern, Summer 2027"
    assert forge["employer"] == "Synthetic Forge" and forge["board"] == "Greenhouse"
    companies = {result["employer"] for result in found if result["kind"] == "company"}
    assert {"Synthetic Forge", "Quiet Co"} <= companies and "Greenhouse" not in companies
    assert roles[QUIET]["employer"] == "Quiet Co" and roles[QUIET]["title"] == "Test Technician"
    # Save and Start application take the same title, employer and link as the card.
    target = ideas._target(forge)
    assert (target["title"], target["employer"], target["official_url"]) == (
        forge["title"],
        forge["employer"],
        FORGE,
    )


def test_a_generic_label_beside_the_title_is_not_the_title_and_a_role_is_not_the_employer(root):
    found = find(
        root,
        [
            hit(
                ORBIT,
                "Avionics Engineering Internship - Synthetic Orbit Industries",
                "Avionics Engineering Internship\nIntern\nLocation: Torrance, CA\nApply now",
            )
        ],
    )
    (role,) = [result for result in found if result["kind"] == "role"]
    assert role["title"] == "Avionics Engineering Internship"
    assert role["employer"] == "Synthetic Orbit Industries"
    assert {result["employer"] for result in found} == {"Synthetic Orbit Industries"}


def test_a_board_posting_that_names_no_employer_says_so(root):
    found = find(root, [hit(QUIET, "Hardware Intern", "Hardware Intern\nLocation: Torrance, CA\nApply")])
    (role,) = [result for result in found if result["kind"] == "role"]
    assert role["employer"] == "Unknown organization" and role["board"] == "Greenhouse"
    assert role["title"] == "Hardware Intern"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Job Application for Analog Intern at Synthetic Forge", ("Analog Intern", "Synthetic Forge")),
        (
            "Avionics Engineering Internship - Synthetic Orbit",
            ("Avionics Engineering Internship", "Synthetic Orbit"),
        ),
        ("Synthetic Orbit | Careers", (None, "Synthetic Orbit")),
        ("Careers at Synthetic Orbit", (None, "Synthetic Orbit")),
        ("Hardware Intern @ Synthetic Labs", ("Hardware Intern", "Synthetic Labs")),
        ("Greenhouse", (None, None)),
        ("Intern", ("Intern", None)),
    ],
)
def test_branded_titles(title, expected):
    assert web_search.branded(title) == expected


def test_a_one_word_label_is_never_a_role_title():
    assert not web_search.role_title("Intern") and not web_search.role_title("Engineer")
    assert web_search.role_title("Test Engineer") and web_search.role_title("Analog Design Intern")
    assert web_search.role_title("Job Application for Analog Design Intern, Summer 2027 at Synthetic Forge")


def _posting(title, organization):
    return json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": title,
            "hiringOrganization": {"@type": "Organization", "name": organization},
        }
    )


def test_a_single_structured_posting_is_trusted_and_competing_ones_are_not():
    html = (
        "<html><head><title>Careers</title><script type='application/ld+json'>{}</script></head>"
        "<body><h1>Avionics Engineering Internship</h1><p>Intern</p><p>Location: Torrance, CA</p>"
        "<a href='/apply'>Apply now</a></body></html>"
    ).format(_posting("Avionics Engineering Intern, Summer 2027", "Synthetic Orbit Industries"))
    page = web_search.page_from_html(ORBIT, html)
    page.kind = "careers"
    assert page.posting == {
        "title": "Avionics Engineering Intern, Summer 2027",
        "employer": "Synthetic Orbit Industries",
    }
    (role,) = web_search.roles_on(page)
    assert role["title"] == "Avionics Engineering Intern, Summer 2027"
    assert role["employer"] == "Synthetic Orbit Industries"
    assert web_search.employer_on([page]) == "Synthetic Orbit Industries"
    # Two postings on one page: neither one's details can be taken for a role.
    two = "<script type='application/ld+json'>[{}, {}]</script><p>Analog Intern</p>".format(
        _posting("Analog Intern", "Synthetic A"),
        _posting("Digital Intern", "Synthetic B"),
    )
    assert web_search.page_from_html(ORBIT, two).posting is None
    # A board named as the hiring organization isn't an employer.
    board = web_search.page_from_html(
        ORBIT,
        "<script type='application/ld+json'>{}</script>".format(_posting("Analog Intern", "Greenhouse")),
    )
    assert board.posting == {"title": "Analog Intern", "employer": None}


def test_pages_that_disagree_about_the_employer_leave_it_unknown():
    first = web_search.page_from_text(
        FORGE, "Job Application for Analog Intern at Synthetic Forge", "careers"
    )
    second = web_search.page_from_text(QUIET, "Job Application for Test Technician at Quiet Co", "careers")
    assert web_search.employer_on([first]) == "Synthetic Forge"
    assert web_search.employer_on([first, second]) is None


def test_board_keys_keep_two_employers_on_one_board_apart():
    assert web_search.board_key(FORGE) == "greenhouse.io/syntheticforge"
    assert web_search.board_key(
        "https://jobs.lever.co/synthetic-labs/0f0f0f0f-0000-4000-8000-000000000001"
    ) == ("lever.co/synthetic-labs")
    assert web_search.board_key("https://synthetic.wd5.myworkdayjobs.com/en-US/careers/job/LA/Intern_R1") == (
        "myworkdayjobs.com/synthetic"
    )
    assert web_search.board_key(ORBIT) is None
    assert web_search.board_home(FORGE) == "https://job-boards.greenhouse.io/syntheticforge"
