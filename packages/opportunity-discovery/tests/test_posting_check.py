"""Before the AI reads the shortlist, the employer's job site says when each role went up."""

import time
from datetime import date, timedelta

import pytest

from opportunity_discovery import posting_check
from opportunity_discovery.http_client import FetchOutcome
from opportunity_discovery.single import JobAnswer

BOARD = "https://job-boards.greenhouse.io/example/jobs/"


def role(number, **extra):
    return {
        "id": f"role_{number}",
        "official_url": f"{BOARD}{number}",
        "posted_date": None,
        "opening": "listed",
        "facts": {"age_days": None, "opening": "listed"},
        **extra,
    }


def test_dates_are_filled_and_gone_listings_marked(tmp_path):
    day = (date.today() - timedelta(days=9)).isoformat()
    roles = [
        role(1),
        role(2),
        role(3, posted_date="2026-01-02"),
        role(4, official_url="https://example.org/4"),
    ]
    asked = []

    def ask(link, _url, _title):
        asked.append(link.req_id)
        if link.req_id == "2":
            return JobAnswer(None, "gone", gone=True)
        return JobAnswer({"id": 1, "first_published": f"{day}T10:00:00-05:00"})

    assert posting_check.check(tmp_path, roles, ask=ask) == 2
    assert sorted(asked) == ["1", "2"]  # A known date and an unsupported site aren't asked about.
    assert roles[0]["facts"]["live"] and "live" not in roles[1]["facts"]
    assert roles[0]["posted_date"] == day and roles[0]["facts"]["age_days"] == 9
    assert roles[1]["opening"] == roles[1]["facts"]["opening"] == "closed"
    assert roles[2]["posted_date"] == "2026-01-02"


def test_a_slow_or_failing_site_changes_nothing(tmp_path):
    def ask(link, _url, _title):
        if link.req_id == "1":
            raise OSError("no network")
        time.sleep(0.5)
        return JobAnswer(None, "late", gone=True)

    roles = [role(1), role(2)]
    assert posting_check.check(tmp_path, roles, ask=ask, seconds=0.05) == 0
    assert [row["opening"] for row in roles] == ["listed", "listed"]


def page(text, url="https://jobs.example.org/postings/5d2a522e", *, status=200, final=None):
    html = "".join(f"<p>{line}</p>" for line in text)
    return FetchOutcome(url=url, final_url=final or url, status=status, text=f"<body>{html}</body>")


JOBS = ["Example", "Open jobs", "Welder", "Buyer", "Driver", "Cook", "Privacy"]


@pytest.mark.parametrize(
    ("outcome", "gone"),
    [
        (page(["Gone"], status=404), True),
        (page(["Robotics Intern", "This role is no longer accepting applications"]), True),
        (page(["Sorry, this position has been filled."]), True),
        (page(JOBS, final="https://jobs.example.org/en"), True),
        (page(["Robotics Intern", "Apply now. We build closed-loop control."]), False),
        (page(["Robotics Intern", "If this job is no longer available, see our other jobs."]), False),
        (page([*JOBS, "Robotics Intern"], final="https://jobs.example.org/en"), False),
        (page(JOBS, final="https://jobs.example.org/login?next=x"), False),
        (page(["Just a moment"], status=403), False),
    ],
)
def test_only_a_page_that_says_so_is_gone(outcome, gone):
    assert posting_check.page_answer(outcome, outcome.url, "Robotics Intern").gone is gone


def test_a_role_from_the_web_is_looked_up_on_its_own_page(tmp_path):
    link = "https://jobs.example.org/postings/"
    web = {"origin": "web", "title": "Robotics Intern"}
    roles = [
        role(1, official_url=f"{link}1", **web),
        role(2, posted_date="2026-01-02", **web),
        role(3, official_url=f"{link}all", **web),
        role(4, official_url=f"{link}all", **web),
        role(5, official_url=f"{link}5", origin="collected", source="web-search", title="Saved"),
        role(6, official_url=f"{link}6", origin="collected", source="example-board", title="Board"),
    ]
    asked = []

    def ask(_link, url, title):
        asked.append((url, title))
        return JobAnswer(None, "gone", gone=True)

    assert posting_check.check(tmp_path, roles, ask=ask) == 3
    # Two roles at one link are a list of jobs, which says nothing about either.
    assert sorted(asked) == [
        (f"{BOARD}2", "Robotics Intern"),
        (f"{link}1", "Robotics Intern"),
        (f"{link}5", "Saved"),
    ]
    assert [row["opening"] for row in roles] == ["closed", "closed", "listed", "listed", "closed", "listed"]
