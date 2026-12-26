"""Posting dates come only from sources that state them, and recency moves the order (3.7)."""

from datetime import date, timedelta

import pytest

from opportunity_discovery import finder
from opportunity_discovery.posting_dates import (
    age_days,
    recency_weight,
    stated_posted_date,
    trusted_posted_date,
)

TODAY = date(2026, 12, 22)


def test_a_collected_date_is_trusted_only_from_providers_that_store_the_posting_date():
    assert trusted_posted_date({"provider": "ashby", "posted_date": "2026-12-19"}, TODAY) == date(
        2026, 12, 19
    )
    assert trusted_posted_date({"provider": "smartrecruiters", "posted_date": "2026-12-01"}, TODAY)
    assert trusted_posted_date({"provider": "greenhouse", "posted_date": "2026-12-19"}, TODAY)
    # Lever states when a posting was created, not when it went up.
    assert trusted_posted_date({"provider": "lever", "posted_date": "2026-12-19"}, TODAY) is None
    assert trusted_posted_date({"provider": "ashby", "posted_date": "2027-01-05"}, TODAY) is None
    assert trusted_posted_date({"provider": "ashby"}, TODAY) is None


@pytest.mark.parametrize(
    ("text", "posted"),
    [
        ('<script>{"@type": "JobPosting", "datePosted": "2026-12-12"}</script>', date(2026, 12, 12)),
        ("Posted December 12", date(2026, 12, 12)),
        ("Posted on Dec 3, 2026", date(2026, 12, 3)),
        ("Date posted: 2026-11-30", date(2026, 11, 30)),
        ("Posted 3 days ago", TODAY - timedelta(days=3)),
        ("Posted a week ago", TODAY - timedelta(days=7)),
        ("Torrance, CA Posted 19d ago", TODAY - timedelta(days=19)),
        ("2mo ago Posted 78 days ago. It may already be filled.", TODAY - timedelta(days=78)),
        ("Posted 3w ago", TODAY - timedelta(days=21)),
        ("Posted 5 hours ago", TODAY),
        ("Posted 30+ days ago", None),
        ("Founded 6d ago", None),
        ("Posted today", TODAY),
        ("Posted yesterday", TODAY - timedelta(days=1)),
        ("Apply by December 30", None),
        ("Updated 2026-12-20", None),
        ("", None),
    ],
)
def test_a_web_posting_date_is_read_only_when_the_posting_states_it(text, posted):
    assert stated_posted_date(text, TODAY) == posted


def test_a_month_without_a_year_is_the_last_one_that_has_passed():
    assert stated_posted_date("Posted December 12", date(2027, 1, 4)) == date(2026, 12, 12)


def test_age_and_its_weight():
    assert age_days("2026-12-19", TODAY) == 3
    assert age_days(None, TODAY) is None
    assert recency_weight(3) == 1
    assert recency_weight(20) == 0
    assert recency_weight(40) == -2
    assert recency_weight(None) == 0  # unknown is neither new nor old


def _role(identifier, supported, posted):
    return {
        "id": identifier,
        "kind": "role",
        "fit": {"supported": ["x"] * supported, "hard_conflicts": []},
        "opening": "listed",
        "posted_date": posted,
    }


def test_fit_and_recency_order_together():
    three_days = str(TODAY - timedelta(days=3))
    forty_days = str(TODAY - timedelta(days=40))
    last_week = str(TODAY - timedelta(days=6))
    order = finder.rank(
        [
            _role("old-strong", 4, forty_days),
            _role("unknown-strong", 4, None),
            _role("new-strong", 4, three_days),
            _role("new-poor", 1, three_days),
            _role("week-strong", 4, last_week),
        ],
        TODAY,
    )
    ids = [row["id"] for row in order]
    # A 3-day-old strong fit ranks above an equal 40-day-old one.
    assert ids.index("new-strong") < ids.index("old-strong")
    # An unknown date isn't treated as old.
    assert ids.index("unknown-strong") < ids.index("old-strong")
    # A new poor fit doesn't outrank a strong fit from last week.
    assert ids.index("week-strong") < ids.index("new-poor")
