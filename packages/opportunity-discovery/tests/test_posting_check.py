"""Before the AI reads the shortlist, the employer's job site says when each role went up."""

import time
from datetime import date, timedelta

from opportunity_discovery import posting_check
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

    def ask(link, _url):
        asked.append(link.req_id)
        if link.req_id == "2":
            return JobAnswer(None, "gone", gone=True)
        return JobAnswer({"id": 1, "first_published": f"{day}T10:00:00-05:00"})

    assert posting_check.check(tmp_path, roles, ask=ask) == 2
    assert sorted(asked) == ["1", "2"]  # A known date and an unsupported site aren't asked about.
    assert roles[0]["posted_date"] == day and roles[0]["facts"]["age_days"] == 9
    assert roles[1]["opening"] == roles[1]["facts"]["opening"] == "closed"
    assert roles[2]["posted_date"] == "2026-01-02"


def test_a_slow_or_failing_site_changes_nothing(tmp_path):
    def ask(link, _url):
        if link.req_id == "1":
            raise OSError("no network")
        time.sleep(0.5)
        return JobAnswer(None, "late", gone=True)

    roles = [role(1), role(2)]
    assert posting_check.check(tmp_path, roles, ask=ask, seconds=0.05) == 0
    assert [row["opening"] for row in roles] == ["listed", "listed"]
