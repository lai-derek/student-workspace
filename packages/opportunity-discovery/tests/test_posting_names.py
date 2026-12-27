"""Find cards: each role's title and employer come from its own posting, never from a hiring
board's name or a generic label. Synthetic markup patterns only."""

import json

import pytest

from opportunity_discovery import finder, ideas, web_search
from opportunity_discovery.adapters.githublist import clean_name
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


# ---------- PR 44 review: titles that start with a role noun, and what isn't an employer ----------

REAL_TITLES = [
    "Intern, Hardware Engineering",
    "Intern - Avionics",
    "Internship, Electrical Engineering (Summer 2027)",
    "Engineer, Propulsion",
    "Co-op, Test Engineering",
]


@pytest.mark.parametrize("title", REAL_TITLES)
def test_a_title_that_starts_with_a_one_word_role_is_still_a_title(title):
    assert web_search.role_title(title)


@pytest.mark.parametrize("label", ["Intern", "Engineer", "Co-op", "Internship"])
def test_a_bare_one_word_label_is_not_a_title(label):
    assert not web_search.role_title(label)


def test_a_careers_page_lists_each_title_that_starts_with_a_role_noun():
    text = "\n".join(line for title in REAL_TITLES for line in (title, "Location: Torrance, CA", "Apply now"))
    page = web_search.page_from_text(
        "https://synthetic-orbit.invalid/careers", f"Open roles\n{text}\nIntern", "careers"
    )
    assert [role["title"] for role in web_search.roles_on(page)] == REAL_TITLES


ORBIT_SITE = "https://synthetic-orbit.invalid/careers/hardware-intern"
ORBIT_BOARD = "https://job-boards.greenhouse.io/syntheticorbit/jobs/5550002"


@pytest.mark.parametrize(
    ("title", "branded", "on_site", "on_board"),
    [
        (
            "Hardware Engineering Intern - Los Angeles, CA",
            ("Hardware Engineering Intern", None),
            "Synthetic Orbit",
            None,
        ),
        (
            "Hardware Intern - Summer 2027 - Synthetic Orbit Industries",
            ("Hardware Intern", "Synthetic Orbit Industries"),
            "Synthetic Orbit Industries",
            "Synthetic Orbit Industries",
        ),
        (
            "Hardware Intern | Remote | Synthetic Orbit",
            ("Hardware Intern", "Synthetic Orbit"),
            "Synthetic Orbit",
            "Synthetic Orbit",
        ),
        ("Hardware Intern | Full-time", ("Hardware Intern", None), "Synthetic Orbit", None),
        (
            "About Us | Synthetic Orbit Industries",
            (None, "Synthetic Orbit Industries"),
            "Synthetic Orbit Industries",
            "Synthetic Orbit Industries",
        ),
        (
            "Contact - Synthetic Orbit Industries",
            (None, "Synthetic Orbit Industries"),
            "Synthetic Orbit Industries",
            "Synthetic Orbit Industries",
        ),
        ("About Us", (None, None), "Synthetic Orbit", None),
        (
            "Test Engineer - Torrance - Synthetic Labs, Inc.",
            ("Test Engineer", "Synthetic Labs, Inc."),
            "Synthetic Labs, Inc.",
            "Synthetic Labs, Inc.",
        ),
    ],
)
def test_a_place_term_job_type_or_page_name_is_never_the_employer(title, branded, on_site, on_board):
    assert web_search.branded(title) == branded
    # With no employer left, the website's name, or unknown on a hiring board.
    assert web_search._name_from(title, ORBIT_SITE) == on_site
    assert web_search._name_from(title, ORBIT_BOARD) == on_board


def _orbit_posting_page():
    html = (
        "<html><head><title>Hardware Engineering Intern | Synthetic Orbit</title>"
        "<script type='application/ld+json'>{}</script></head><body><h1>Hardware Engineering Intern</h1>"
        "<p>Location: Torrance, CA</p><p>Req ID: HW-2027-01</p><a href='/apply'>Apply now</a></body></html>"
    ).format(_posting("Hardware Engineering Intern, Summer 2027", "Synthetic Orbit Industries"))
    page = web_search.page_from_html(ORBIT_SITE, html)
    page.kind = "careers"
    return page


def test_the_page_s_own_posting_names_the_employer_over_the_search_title():
    facts = web_search.company_facts(
        "Los Angeles, CA", "https://synthetic-orbit.invalid/", [_orbit_posting_page()], FILTERS
    )
    assert facts["name"] == "Synthetic Orbit Industries"
    (role,) = facts["roles"]
    assert role["employer"] == "Synthetic Orbit Industries"
    # Without a posting, the search title's name still stands.
    plain = web_search.page_from_text(
        ORBIT_SITE, "Hardware Engineering Intern\nLocation: Torrance, CA\nApply", "careers"
    )
    assert (
        web_search.company_facts("Synthetic Orbit", "https://synthetic-orbit.invalid/", [plain], FILTERS)[
            "name"
        ]
        == "Synthetic Orbit"
    )


def test_a_posting_page_named_by_its_browser_title_and_its_heading_is_one_role():
    page = _orbit_posting_page()
    lines = page.text.splitlines()
    assert (
        lines[0] == "Hardware Engineering Intern | Synthetic Orbit"
        and lines[1] == "Hardware Engineering Intern"
    )
    (role,) = web_search.roles_on(page)
    assert role["title"] == "Hardware Engineering Intern, Summer 2027"
    assert role["employer"] == "Synthetic Orbit Industries"
    assert role["requisition"] == "HW-2027-01" and role["location"] == "Torrance, CA"


def test_the_corrected_names_reach_find_cards(root):
    found = find(
        root,
        [
            hit(
                "https://synthetic-orbit.invalid/careers/avionics-intern",
                "Intern, Avionics - Los Angeles, CA",
                "Intern, Avionics\nLocation: Torrance, CA\nApply now",
            )
        ],
    )
    (role,) = [result for result in found if result["kind"] == "role"]
    assert role["title"] == "Intern, Avionics"
    assert role["employer"] == "Synthetic Orbit" and "Los Angeles" not in {r["employer"] for r in found}


def test_an_about_page_names_the_company_alone():
    assert web_search.branded("About Acme Robotics")[1] == "Acme Robotics"


def test_an_employer_spelled_as_its_web_address_gets_its_words_back():
    assert web_search._employer("Synthetic-orbit-inc") == "Synthetic Orbit Inc"
    assert web_search._employer("Hewlett-Packard") == "Hewlett-Packard"


def test_a_title_loses_its_empty_brackets():
    assert clean_name("Embedded Software Intern ()") == "Embedded Software Intern"
    assert clean_name("Embedded Software Intern (Summer)") == "Embedded Software Intern (Summer)"
