"""A search result that is one posting's page: one role with its own facts, and an honest account of
whose site it's on. Layouts seen in live results, with synthetic companies."""

from datetime import date

import pytest
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import finder, fit, posting_page, skills, web_search
from opportunity_discovery.finder import Filters, SearchRequest
from tests.test_review import make_workspace

TODAY = date(2026, 12, 23)
FILTERS = Filters(location="Los Angeles", interests=["hardware"], kinds=["role", "company"])
BOARD = "https://job-boards.greenhouse.io/syntheticforge/jobs/5550001"
GETHIRED = "https://getjobbed.dev/jobs/orbit/10001-hardware-intern"
INVESTOR = "https://jobs.synthetic-ventures.invalid/companies/orbit/jobs/10000001-avionics-intern"

PAGES = [
    # (search title, link, text) -> title, employer, third party, place, posted
    (
        "Hardware Engineering Intern (Mechanical &… at Orbit",
        GETHIRED,
        "Hardware Engineering Intern (Mechanical &… at Orbit\n# Hardware Engineering Intern (Mechanical & "
        "Electrical)\n Orbit YC W24• Robotics\n Los Angeles, CA Posted 19d ago\n## Full description\nRigs.",
        (
            "Hardware Engineering Intern (Mechanical & Electrical)",
            "Orbit",
            True,
            "Los Angeles, CA",
            "2026-12-04",
        ),
    ),
    (
        "Electrical Engineering Internship (Summer 2027) at Orbit",
        "https://hirocareers.com/jobs/00000000-0000-4000-8000-000000000001",
        "Electrical Engineering Internship (Summer 2027) at Orbit\n# Electrical Engineering Internship "
        "(Summer 2027)\nOrbit · El Segundo, CA\nFull-time On-site 2mo ago Posted 78 days ago. It may already "
        "be filled.\n## About the role\nBench work.",
        ("Electrical Engineering Internship (Summer 2027)", "Orbit", True, "El Segundo, CA", "2026-10-06"),
    ),
    (
        "Avionics Internship - Summer 2027 @ Orbit Space Industries | Synthetic Ventures Job Board",
        INVESTOR,
        "Avionics Internship - Summer 2027 @ Orbit Space Industries | Synthetic Ventures Job Board\n"
        "## Avionics Internship - Summer 2027\nOrbit Space Industries\nIntern\nEl Segundo, CA, USA\n"
        "Posted on Oct 1, 2026",
        ("Avionics Internship - Summer 2027", "Orbit Space Industries", True, "El Segundo, CA", "2026-10-01"),
    ),
    (
        "Vehicle Test Internship at Orbit Space…",
        "https://interninsider.me/internships/orbit/vehicle-test-internship-00000002",
        "Vehicle Test Internship at Orbit Space…\n# Vehicle Test Internship\nOrbit Space Industries· Posted "
        "October 1, 2026\n## Key details\nEl Segundo, California, United States",
        ("Vehicle Test Internship", "Orbit Space Industries", True, "El Segundo, California", "2026-10-01"),
    ),
    (
        "Orbit Power Electronics Internship | Welcome to the Jungle (formerly Otta)",
        "https://app.welcometothejungle.com/jobs/SynthA1",
        "Orbit Power Electronics Internship | Welcome to the Jungle (formerly Otta)\n"
        "# Power Electronics Internship, Orbit\n## Summer 2027\nOffice located in El Segundo, CA",
        ("Power Electronics Internship", "Orbit", True, "El Segundo, CA", None),
    ),
    (
        "Robotics Engineering Intern - SYN LAB",
        "https://lab.synthetic-school.invalid/jobs/robotics-engineering-intern/",
        "Robotics Engineering Intern - SYN LAB\n# Robotics Engineering Intern\n Employer Orbit Robotics\n"
        " Employment Type Full Time",
        ("Robotics Engineering Intern", "Orbit Robotics", True, None, None),
    ),
    (
        "Engineering Intern, Spring and Summer 2027 at Orbit Dynamics, Inc · Long Beach | Feeny",
        "https://feeny.ai/job/engineering-intern-orbit-synthetic01",
        "Engineering Intern, Spring and Summer 2027 at Orbit Dynamics, Inc · Long Beach | Feeny\n"
        "Orbit Dynamics, Inc· Long Beach· $30–$50/hr· 6d ago",
        ("Engineering Intern, Spring and Summer 2027", "Orbit Dynamics, Inc", True, None, "2026-12-17"),
    ),
    # The employer's own hiring board, and its own site.
    (
        "2027 Summer Internship - Engineering (Southern California) at Orbit",
        "https://orbit.wd1.myworkdayjobs.com/en-US/Careers/job/LA/2027-Summer-Internship_JR100001",
        "# 2027 Summer Internship - Engineering (Southern California) at Orbit\n- **Company:** Orbit\n"
        "- **Location:** Torrance, CA\n- **Published:** 2026-09-21",
        (
            "2027 Summer Internship - Engineering (Southern California)",
            "Orbit",
            False,
            "Torrance, CA",
            "2026-09-21",
        ),
    ),
    (
        "Job Application for Controls Intern at Orbit (Confidential)",
        BOARD,
        "Job Application for Controls Intern at Orbit (Confidential)\n# Controls Intern\nTorrance, CA",
        ("Controls Intern", "Orbit", False, "Torrance, CA", None),
    ),
    (
        "Test Intern at Orbit Space",
        "https://careers.orbitspace.invalid/roles/test-intern",
        "# Test Intern at Orbit Space\nLocation: Torrance, CA\nApply now",
        ("Test Intern", "Orbit Space", False, "Torrance, CA", None),
    ),
]


@pytest.mark.parametrize(("title", "url", "text", "expected"), PAGES, ids=[page[3][0][:30] for page in PAGES])
def test_a_posting_s_page_is_read_as_one_role(title, url, text, expected):
    found = posting_page.read(title, url, text, TODAY)
    assert (found.title, found.employer, found.third_party, found.location, found.posted) == expected
    assert not found.closed


@pytest.mark.parametrize(
    ("title", "url", "text"),
    [
        ("Orbit | Careers", "https://orbit.invalid/careers", "Orbit | Careers\nTest Intern\nApply now"),
        ("Orbit - Hardware Engineer", "https://orbit.invalid/", "Orbit\nWe build things"),
        ("Ada Example - Engineer", "https://orbit.invalid/team/ada", "Ada Example\nEngineer since 2019"),
        (
            "2027 Engineering Internships in Los Angeles, CA — 110+ available roles",
            "https://www.internships.com/browse/engineering/los-angeles-ca",
            "Engineering internships in Los Angeles",
        ),
    ],
)
def test_a_company_list_or_staff_page_is_not_one_posting(title, url, text):
    assert posting_page.read(title, url, text, TODAY) is None


def test_a_school_page_never_names_its_career_office_and_an_expired_listing_is_closed():
    found = posting_page.read(
        "2027 Electrical Engineer Intern – Career Development Office Synthetic College",
        "https://cdo.synthetic-college.invalid/jobs/2027-electrical-engineer-intern/",
        "# 2027 Electrical Engineer Intern\nthe job listing Expires on November 21, 2026",
        TODAY,
    )
    assert found.employer is None and found.closed


def test_a_team_in_a_heading_is_not_the_employer():
    found = posting_page.read("Intern - Avionics", BOARD, "# Intern - Avionics\nTorrance, CA\nApply", TODAY)
    assert (found.title, found.employer) == ("Intern - Avionics", None)


@pytest.mark.parametrize(
    ("title", "term"),
    [
        ("Test Intern (Summer 2027)", "summer 2027"),
        ("Autumn 2027 Co-op", "fall 2027"),
        ("Intern (Spring/Summer 2027)", None),
        ("Test Intern", None),
    ],
)
def test_the_term_comes_from_a_title_that_names_one(title, term):
    assert posting_page.term_of(title) == term


@pytest.mark.parametrize(
    ("url", "name", "own"),
    [
        ("https://www.acmespace.invalid/x", "Acme Space, Inc.", True),
        ("https://careers.acme.invalid/x", "Acme", True),
        ("https://builtin.com/job/x/1", "Acme", False),
        ("https://spc.invalid/x", "Synthetic Propulsion Co", True),
    ],
)
def test_whose_site_a_page_is_on(url, name, own):
    assert posting_page.belongs_to(url, name) is own


# ---------- through a whole Find ----------


class Search:
    def __init__(self, hits):
        self.hits, self.read = hits, []

    def __call__(self, url, headers, body, timeout):
        if url == web_search.SEARCH_URL:
            return 200, {"results": self.hits}
        self.read += body["urls"]
        return 200, {"results": []}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv(web_search.ENV_KEY, "synthetic-key-not-real")
    root = make_workspace(tmp_path)
    web_search.set_external_search(root, True)
    return root


def hit(title, url, text, links=()):
    return {"url": url, "title": title, "text": text, "extras": {"links": list(links)}}


def find(root, *hits):
    transport = Search(list(hits))
    request = SearchRequest(text="hardware internship near LA", filters=FILTERS, mode="combined")
    run = web_search.run_search(root, request, corpus=finder.Corpus(), transport=transport)
    return [result for result in run["results"] if result["origin"] == "web"], transport


BODY = "\n## About the role\nBuild test rigs.\n## Requirements\n- Soldering\n- Python\n"


def test_a_role_on_somebody_else_s_site_says_where_it_is_listed(root):
    title, url, text, _ = PAGES[0]
    found, transport = find(
        root,
        hit(title, url, text + BODY, ["https://getjobbed.dev/about", "https://getjobbed.dev/careers"]),
        hit(
            "Test Intern at Quiet Labs",
            "https://getjobbed.dev/jobs/quiet/1",
            "# Test Intern\nTorrance, CA" + BODY,
        ),
    )
    roles = {role["employer"]: role for role in found if role["kind"] == "role"}
    assert set(roles) == {"Orbit", "Quiet Labs"}  # two employers on one site stay two
    orbit = roles["Orbit"]
    assert (orbit["opening"], orbit["board"]) == ("listed", "getjobbed.dev")
    assert orbit["posted_date"]
    assert "Soldering" in orbit["requirements_text"]
    assert orbit["evidence"]["work"]["value"].startswith("Rigs")
    companies = [result for result in found if result["kind"] == "company"]
    assert all(company["official_url"] is None and company["opening"] == "listed" for company in companies)
    assert transport.read == []  # the job site's own pages say nothing about the employer
    assert finder.public_facts(root)["companies"] == {}


def test_a_link_to_the_employer_s_own_hiring_board_is_followed(root):
    title, url, text, _ = PAGES[0]
    own, other = "https://jobs.lever.co/orbit", "https://jobs.lever.co/quietlabs"
    assert find(root, hit(title, url, text, [own]))[1].read == [own]
    assert find(root, hit(title, url, text, [other]))[1].read == []


def test_a_repeated_heading_is_one_role_and_a_second_posting_is_kept(root):
    text = "Job Application for Test Intern (Summer 2027) at Synthetic Forge\n# Test Intern (Summer 2027)\n"
    second = BOARD.replace("5550001", "5550002")
    found, _ = find(
        root,
        hit("Test Intern (Summer 2027)", BOARD, text + "TEST INTERN (SUMMER 2027)\nTorrance, CA" + BODY),
        hit(
            "Job Application for Bench Intern at Synthetic Forge",
            second,
            "# Bench Intern\nTorrance, CA" + BODY,
        ),
    )
    roles = [result for result in found if result["kind"] == "role"]
    assert sorted(role["title"] for role in roles) == ["Bench Intern", "Test Intern (Summer 2027)"]
    assert {role["opening"] for role in roles} == {"verified-opening"}
    assert {role["employer"] for role in roles} == {"Synthetic Forge"}
    assert next(role for role in roles if role["title"].startswith("Test"))["term"] == "summer 2027"


def test_the_employer_s_own_listing_wins_over_the_same_role_elsewhere(root):
    found, _ = find(
        root,
        hit(
            "Test Intern at Synthetic Forge", "https://getjobbed.dev/jobs/f/1", "# Test Intern\nTorrance, CA"
        ),
        hit("Job Application for Test Intern at Synthetic Forge", BOARD, "# Test Intern\nTorrance, CA"),
    )
    (role,) = [result for result in found if result["kind"] == "role"]
    assert role["official_url"] == BOARD and role["opening"] == "verified-opening"
    assert role["also_seen"] == ["https://getjobbed.dev/jobs/f/1"]


def test_unnamed_employers_are_never_combined(root):
    text = "# Test Intern\nTorrance, CA\nApply"
    found, _ = find(
        root,
        hit("Test Intern", "https://getjobbed.dev/jobs/a/1", text),
        hit("Test Intern", "https://hirocareers.com/jobs/b2", text),
    )
    assert [result["employer"] for result in found] == ["Unknown organization"] * 2


def test_a_job_site_or_posting_title_saved_as_a_company_is_left_out():
    def kept(name, website):
        return posting_page.remembered_as_company({"name": name, "website": website})

    assert kept("Orbit Design", "https://orbit.invalid/")
    assert not kept("Orbit", "https://builtin.com/")
    assert not kept("Electrical Engineer Intern (Summer 2027) at Orbit", "https://jobs.gem.com/")


def test_skills_of_an_earlier_result_count_only_its_roles(root):
    request = SearchRequest(text="hardware", filters=FILTERS)
    run = finder.new_run(root, request)
    roles = [
        {
            "id": f"opp_{n}",
            "kind": "role",
            "title": "Test Intern",
            "requirements_text": "Requirements\n- Python",
        }
        for n in range(5)
    ]
    ids = [role["id"] for role in roles[:3]]
    run.update({"status": "done", "results": roles, "rounds": [{"result_ids": ids}, {}]})
    finder.write_run(root, run)
    assert skills.for_run(root, run["id"])["roles"] == 5
    assert skills.for_run(root, run["id"], 0)["roles"] == 3
    assert skills.for_run(root, run["id"], 1)["roles"] == 5  # kept before its list was
    with pytest.raises(WorkspaceStateError):
        skills.for_run(root, run["id"], 2)


# ---------- names, places, pay and qualifications as real postings write them ----------


@pytest.mark.parametrize(
    ("slug", "body", "name"),
    [
        ("Orbitalworks", "At Orbital Works, we build engines.", "Orbital Works"),
        ("Orbitfuturecorp", "Orbit builds machines. At Orbit you will learn.", "Orbit"),
        ("Orbitfuturecorp", "Orbit is named once.", "Orbitfuturecorp"),
        ("Orbital Works", "ORBITALWORKS", "Orbital Works"),
        ("orbit", "About Orbit", "Orbit"),
    ],
)
def test_a_board_s_one_word_name_is_spelled_as_the_posting_spells_it(slug, body, name):
    assert posting_page._spelled(slug, body) == name


def test_a_title_that_ends_in_its_term_still_gives_up_its_employer():
    found = posting_page.read(
        "Turbopump Intern Summer 2027 at Orbitalworks",
        BOARD.replace("syntheticforge", "orbitalworks"),
        "# Turbopump Intern Summer 2027 at Orbitalworks\n- **Company:** Orbitalworks\n"
        "- **Location:** US-CA-EL SEGUNDO-E01 ~ 1 Example Blvd ~ BLDG E01\nAt Orbital Works we build.",
        TODAY,
    )
    assert (found.title, found.employer) == ("Turbopump Intern Summer 2027", "Orbital Works")
    assert found.location == "El Segundo, CA"


@pytest.mark.parametrize(
    ("required", "preferred"),
    [
        ("**Basic Qualifications:**", "**Preferred Skills & Experience:**"),
        ("## Required qualifications", "## Desired qualifications"),
        ("**Qualifications You Must Have:**", "**Qualifications We Prefer:**"),
        ("### **Basic Success Criteria**", "### **Preferred Success Criteria**"),
        ("YOU\u2019LL BRING THESE QUALIFICATIONS ", "THESE QUALIFICATIONS WOULD BE NICE TO HAVE "),
        ("Basic Qualifications:", "Nice to Have:"),
    ],
)
def test_qualifications_are_found_under_the_headings_employers_use(required, preferred):
    text = (
        f"# Test Intern\nWe build rigs.\n{required}\n- Pursuing an engineering degree\n{preferred}\n"
        "- Python\n**What We Offer:**\n- Free lunch"
    )
    section = web_search.requirements_section(text)
    assert "Free lunch" not in section and "We build rigs" not in section
    rows = fit.requirements(section)
    assert [(row["text"], row["mandatory"]) for row in rows] == [
        ("Pursuing an engineering degree", True),
        ("Python", False),
    ]


def test_qualifications_listed_under_no_heading_are_the_posting_s_own_bullets():
    text = (
        "# Test Intern\n- Build test rigs\n- Pursuing a degree in engineering\n- Lab experience\n"
        "## Benefits\n- Lunch"
    )
    assert web_search.requirements_section(text) == "- Pursuing a degree in engineering\n- Lab experience"
    assert web_search.requirements_section("# About us\nWe value experience.") == ""


def test_a_preference_in_a_sentence_is_not_a_heading_and_us_does_not_end_one():
    rows = fit.requirements("Preferred experience with Python\nMust be a U.S. Person by the start date.")
    assert [row["text"] for row in rows] == [
        "Preferred experience with Python",
        "Must be a U.S. Person by the start date.",
    ]


def test_a_pay_paragraph_shows_its_amount():
    paragraph = "Compensation and Benefits\nThe hourly pay for this role is $30\u2013$40 per hour, depending."
    assert finder._pay(paragraph) == {"text": "$30\u2013$40 per hour", "unit": "hour"}
    assert finder._pay("$34 per hour")["text"] == "$34 per hour"


# ---------- whose site it is, decided by the site and the employer, not a list of names ----------


@pytest.mark.parametrize(
    ("url", "listing"),
    [
        ("https://hardwareinterns.invalid/internships/orbit-1", True),
        ("https://careersinhardware.invalid/jobs/test-intern-12t8", True),
        ("https://getjobbed.dev/jobs/orbit/1", True),
        ("https://builtin.com/job/x/1", True),
        ("https://careers.orbit.invalid/roles/1", False),
        ("https://orbit.invalid/careers/1", False),
        ("https://internationalorbit.invalid/1", False),
        ("https://jobs.lever.co/orbit/1", False),
    ],
)
def test_a_job_site_is_known_by_its_own_address(url, listing):
    assert posting_page.job_site(url) is listing


def test_an_employer_with_a_place_after_it_and_a_site_that_is_not_its_own():
    title = "Test Intern (Summer 2027) at Orbit, Los Angeles"
    found = posting_page.read(
        title, "https://hardwareinterns.invalid/internships/orbit-1", f"# {title}", TODAY
    )
    assert (found.title, found.employer, found.third_party) == ("Test Intern (Summer 2027)", "Orbit", True)
    # Without the word "at", a name the site doesn't share still isn't the site's owner.
    quiet = posting_page.read("Test Intern | Orbit", "https://school.invalid/listing/1", "Test Intern", TODAY)
    assert (quiet.employer, quiet.third_party) == ("Orbit", True)


def test_a_job_site_s_list_is_never_one_company_s_roles(root):
    url = "https://careersinhardware.invalid/jobs"
    listing = "Hardware jobs\nTest Engineer\nApply now\nBench Technician\nApply now"
    found, transport = find(
        root,
        hit("Hardware jobs", url + "?skill=bench", listing),
        hit(
            "Test Intern at Orbit | Careers in Hardware",
            url + "/test-intern-1",
            "# Test Intern" + BODY,
            [url],
        ),
    )
    roles = [result for result in found if result["kind"] == "role"]
    assert [(role["employer"], role["title"], role["opening"]) for role in roles] == [
        ("Orbit", "Test Intern", "listed")
    ]
    assert transport.read == []


def test_only_a_board_s_own_code_is_respelled_and_a_missing_name_is_found():
    text = "# Test Intern\nAbout Synthetic Forge\nEqual Opportunity Orbit is an equal opportunity employer."
    named = posting_page.read("Test Intern at Orbit", BOARD, text, TODAY)
    assert named.employer == "Orbit"
    assert posting_page.read("Test Intern", BOARD, text, TODAY).employer == "Synthetic Forge"
    assert posting_page.read("Test Intern", BOARD, "# Test Intern\nApply", TODAY).employer is None


def test_a_tenant_code_gives_way_to_the_employer_the_posting_signs_with():
    body = "Build things.\n*Orbit Defense is an Equal Opportunity Employer. All welcome.*"
    assert posting_page._spelled("Globalcode", body) == "Orbit Defense"
    assert posting_page._spelled("Globalcode", "At Globalcode\n" + body) == "Orbit Defense"
    assert posting_page._spelled("Globalcode", "We are an Equal Opportunity Employer.") == "Globalcode"


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (
            "We raised more than $500M in funding and offer up to $350/day for childcare.",
            None,
        ),
        (
            "The salary range for this role is 42,000 USD - 88,000 USD. It is a good faith estimate.",
            "42,000 USD - 88,000 USD",
        ),
        (
            "Interns are paid well for their work, at a rate of $28.00 USD Hourly in California.",
            "$28.00 USD Hourly",
        ),
    ],
)
def test_only_an_amount_that_is_pay_is_shown_as_pay(text, shown):
    pay = finder._pay(text)
    assert (pay and pay["text"]) == shown


def test_a_browser_title_s_site_name_and_the_page_s_short_facts_are_left_out():
    found = posting_page.read(
        "Circuits Internship at Synthetic Labs — Sparklight",
        "https://sparklight.example/jobs/circuits-internship-123",
        "# Circuits Internship\nat Synthetic Labs · 101-250 employees\nPosted\n7d ago\n"
        "## About the company\nSynthetic Labs builds small instruments for student workshops.\n",
        TODAY,
    )
    assert found is not None and found.employer == "Synthetic Labs"
    assert found.work == "Synthetic Labs builds small instruments for student workshops."
