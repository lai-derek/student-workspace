"""When a role was posted, only from sources that state it, and how old that makes it.

Home and Find read posting dates the same way:

- A collected role's `posted_date` is trusted only from providers whose exports store the
  posting date there (Ashby and SmartRecruiters). Older exports stored Greenhouse's update time in
  the same field, so it isn't a posting date. A date in the future is never trusted.
- A web role's date is read only when its own posting states it: structured data (`datePosted`)
  or text such as "Posted December 12" or "Posted 3 days ago". A search engine's date for a page
  is not a posting date.
- When the app first saw a role is kept separately and never shown as the posting date. An
  unknown posting date is never treated as old.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

TRUSTED_PROVIDERS = frozenset({"ashby", "smartrecruiters"})
RECENT_DAYS = 7
OLD_DAYS = 30
_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_STRUCTURED = re.compile(r'"datePosted"\s*:\s*"(\d{4}-\d{2}-\d{2})')
_ISO_TEXT = re.compile(r"\b(?:date\s+)?posted(?:\s+on)?\s*:?\s*(\d{4}-\d{2}-\d{2})\b", re.I)
_MONTH_TEXT = re.compile(
    r"\b(?:date\s+)?posted(?:\s+on)?\s*:?\s*([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
    re.I,
)
# "Posted 3 days ago", and the short forms job sites print: "Posted 19d ago", "Posted 2mo ago".
_AGO = r"(?:(\d{1,3})\s*|(?:an?|one)\s+)(hour|hr|h|day|d|week|wk|w|month|mo)s?\s+ago\b"
_RELATIVE = re.compile(rf"\bposted\s*:?\s+{_AGO}|\bposted\s*:?\s+(today|yesterday)\b", re.I)
_DAYS = {"h": 0, "d": 1, "w": 7, "m": 30}
# Under a posting's own heading: a "Published: 2026-12-12" fact, or "Torrance · $30/hr · 6d ago".
_PUBLISHED = re.compile(r"^[-*\s]*(?:date )?published\s*:\**\s*(\d{4}-\d{2}-\d{2})\b", re.I | re.M)
_BARE_AGO = re.compile(rf"[·•|]\s*{_AGO}\s*$", re.I | re.M)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def trusted_posted_date(candidate: dict[str, Any], today: date) -> date | None:
    """A collected role's posting date, when its provider stores one there; None otherwise."""
    posted = _day(candidate.get("posted_date"))
    if candidate.get("provider") not in TRUSTED_PROVIDERS or posted is None or posted > today:
        return None
    return posted


def stated_posted_date(text: str | None, today: date) -> date | None:
    """The posting date a posting's own text or structured data states, or None."""
    if not text:
        return None
    found: date | None = None
    if match := _STRUCTURED.search(text) or _ISO_TEXT.search(text):
        found = _day(match.group(1))
    elif match := _MONTH_TEXT.search(text):
        month = _MONTHS.get(match.group(1).lower())
        if month:
            year = int(match.group(3)) if match.group(3) else today.year
            try:
                found = date(year, month, int(match.group(2)))
            except ValueError:
                found = None
            # "Posted December 12" read in January is last year's December.
            if found and not match.group(3) and found > today:
                found = found.replace(year=found.year - 1)
    elif match := _RELATIVE.search(text):
        if match.group(3):
            found = today - timedelta(days=0 if match.group(3).lower() == "today" else 1)
        else:
            found = _ago(match, today)
    if found is None or found > today or found < today - timedelta(days=730):
        return None
    return found


def _ago(match: re.Match[str], today: date) -> date:
    count = int(match.group(1)) if match.group(1) else 1
    return today - timedelta(days=count * _DAYS[match.group(2)[0].lower()])


def listed_posted_date(top: str, today: date) -> date | None:
    """The date in the heading and facts at the top of a page that holds one posting. Such a page
    can also give it as a "Published" fact or a bare "6d ago" beside the place and pay."""
    if found := stated_posted_date(top, today):
        return found
    if match := _PUBLISHED.search(top):
        day = _day(match.group(1))
    elif match := _BARE_AGO.search(top):
        day = _ago(match, today)
    else:
        return None
    return None if day is None or day > today or day < today - timedelta(days=730) else day


def stated_day(text: str) -> date | None:
    """A full written date, such as "November 21, 2026" or "2026-11-21"."""
    if day := _day(text):
        return day
    match = re.match(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})$", text.strip())
    month = _MONTHS.get(match.group(1).lower()) if match else None
    try:
        return date(int(match.group(3)), month, int(match.group(2))) if match and month else None
    except ValueError:
        return None


def age_days(posted: Any, today: date) -> int | None:
    """Whole days since the posting date, or None when it's unknown."""
    day = _day(posted) if posted else None
    return None if day is None else max(0, (today - day).days)


def recency_weight(age: int | None) -> int:
    """How recency moves a role in the order: up for this week, down past a month, 0 when unknown."""
    if age is None:
        return 0
    if age <= RECENT_DAYS:
        return 1
    return -2 if age > OLD_DAYS else 0
