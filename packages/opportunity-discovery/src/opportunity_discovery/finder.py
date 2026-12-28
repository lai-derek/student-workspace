"""Find roles and companies for the student: the shared search contract and the local search.

A search reads what is already in the selected workspace: the collected roles, the
postings the student added, the companies saved in Outreach and the companies an
earlier web search surfaced. It never creates a company, job or application.

The contract, agreed once for every entry point (Opportunities, Outreach and the
Assistant):

- **Search**: a run ID, the explicit filters, the profile-derived defaults and where
  each came from, the term, the mode and the status of each source.
- **Result**: a stable role or company ID, its kind, employer, official and source
  URLs, the observed date and the evidence for location, size and work. Roles also
  carry term, pay with its units, deadline and opening status when a source states
  them. Anything no source states is `unknown`.
- **Fit**: see `fit.py`. Company-only observations describe relevance, never job
  eligibility.
- **Saved idea**: see `ideas.py`.

Public page facts and private matches are kept apart: public facts in
`finder/public.json`, a run's private matches only in its own run file.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from student_workspace.state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_workspace,
    state_file,
    utc_now,
    workspace_lock,
)

from .availability import ENGAGEMENT_TYPES
from .config import COLLECTOR_STATE
from .urlnorm import normalize_url

FOLDER = f"{COLLECTOR_STATE}/finder"
RUN_ID = re.compile(r"^find_[0-9a-f]{16}$")
Kind = Literal["role", "company"]
Mode = Literal["local", "combined"]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]

# Sites that need a sign-in or only repeat other sites' postings; their pages are never read.
GATED_DOMAINS = frozenset(
    {
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "joinhandshake.com",
        "handshake.com",
        "ziprecruiter.com",
        "monster.com",
        "simplyhired.com",
        "facebook.com",
        "instagram.com",
        "x.com",
        "twitter.com",
        # Opened only by the student; their terms don't allow automated reading (see single.NOT_READ).
        "wellfound.com",
        "angel.co",
        "workatastartup.com",
        "ycombinator.com",
    }
)
OPENING_STATES = ("verified-opening", "listed", "no-opening-found", "closed", "unknown")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _both() -> list[Kind]:
    return ["role", "company"]


class Filters(Record):
    """What the student is looking for. Every field is shown and editable before a search."""

    location: Short | None = None
    term: Short | None = None
    interests: list[Keyword] = Field(default_factory=list, max_length=12)
    category: Short | None = None
    kinds: list[Kind] = Field(default_factory=lambda: _both(), min_length=1, max_length=2)
    engagement: list[str] = Field(default_factory=list, max_length=len(ENGAGEMENT_TYPES))
    # "beginner" when the student asked for a first or entry-level role; it rules out senior roles.
    level: Literal["beginner"] | None = None
    smaller_companies: bool = False
    hands_on: bool = False
    include_closed: bool = False
    # Anything else the request asks for, in plain phrases ("small teams", "no pure software").
    # The AI reads them from the request; they guide its searches and review, never a filter.
    other_wants: list[Keyword] = Field(default_factory=list, max_length=8)


class Limits(Record):
    """Run limits. Defaults follow the original design; the hard ceilings can't be exceeded."""

    searches: int = Field(default=6, ge=1, le=15)
    hits_per_search: int = Field(default=10, ge=1, le=10)
    candidates: int = Field(default=40, ge=1, le=100)
    companies: int = Field(default=10, ge=1, le=25)
    pages_per_company: int = Field(default=6, ge=1, le=10)
    excerpt_chars: int = Field(default=8000, ge=500, le=8000)
    fallback_companies: int = Field(default=3, ge=0, le=10)
    tool_calls: int = Field(default=100, ge=1, le=250)


class SearchRequest(Record):
    # The student's own words stay in the workspace; they are never sent to a search service.
    text: Annotated[str, StringConstraints(max_length=2000)] = ""
    filters: Filters
    mode: Mode = "local"
    limits: Limits = Limits()


# ---------- interpreting a request ----------

_SEASONS = ("spring", "summer", "fall", "autumn", "winter")
_LOCATION = re.compile(
    r"\b(?:near|in|around|based in)\s+((?:[A-Z][\w.'-]*)(?:\s+[A-Z][\w.'-]*){0,3})(?=$|[\s,.;!?])"
)
_NOT_PLACES = {"My", "The", "A", "An", "Summer", "Spring", "Fall", "Winter", "Autumn", "June", "July"}
_CATEGORIES = (
    "engineering",
    "research",
    "design",
    "marketing",
    "finance",
    "software",
    "hardware",
    "operations",
    "data",
    "biology",
    "chemistry",
    "education",
    "policy",
)


def resolve_term(text: str, today: date) -> tuple[str | None, str | None]:
    """A season and year, and a visible note when a relative date was resolved."""
    lowered = text.lower()
    explicit = re.search(r"\b(spring|summer|fall|autumn|winter)\s+(20\d\d)\b", lowered)
    if explicit:
        season = "fall" if explicit.group(1) == "autumn" else explicit.group(1)
        return f"{season} {explicit.group(2)}", None
    relative = re.search(r"\b(this|next|coming)\s+(spring|summer|fall|autumn|winter)\b", lowered)
    if not relative:
        return None, None
    season = "fall" if relative.group(2) == "autumn" else relative.group(2)
    start = {"spring": 3, "summer": 6, "fall": 9, "winter": 12}[season]
    year = today.year if today.month <= start else today.year + 1
    if relative.group(1) == "next" and today.month <= start:
        year += 1
    term = f"{season} {year}"
    return term, f'"{relative.group(0)}" read as {term.capitalize()}.'


# Phrases that ask for roles that fit the student's own background, like "my interests" does.
_FROM_PROFILE = re.compile(
    r"\bmy interests\b|\bfit(?:s)?\s+(?:my|the)\s+(?:profile|background)\b|\bi\s+fit\b|\bfor me\b|"
    r"\bi'?m qualified\b|\bi am qualified\b|\bqualified for\b|"
    r"\bbased on my (?:background|profile|experience)\b|"
    r"\bmatch(?:es)? my (?:profile|background|experience)\b",
    re.I,
)
_BEGINNER = re.compile(r"\bbeginners?\b|\bentry[- ]level\b|\bfirst internship\b|\bno experience\b", re.I)


# Words of a request that don't say what the work is about.
_PLAIN_WORDS = frozenset(
    """
    a about after all along also am an and any anything anywhere are area around as at autumn based be
    beginner beginners best can co-op co-ops companies company could entry entry-level even experience fall
    fellowship fellowships find first for from full-time get give good hands-on have help hiring i i'd i'm
    if in intern interns internship internships into is it job jobs level like local look looking me more my
    near nearby need new next no not of on open opening openings opportunities opportunity or paid part-time
    place places please position positions posted posting postings prefer preferably program programs remote
    role roles search show small smaller some something spring startup startups student students summer that
    the there these this to want where which who winter with work working would year you
    """.split()  # noqa: SIM905
)


def _subjects(text: str, *used: str | None) -> list[str]:
    """What the request is about: the words the other fields didn't use, neighbors kept together."""
    for part in filter(None, used):
        text = re.sub(re.escape(part), ",", text, flags=re.I)
    phrases: list[list[str]] = [[]]
    for token in re.findall(r"[A-Za-z][\w+#'’-]*|[^\sA-Za-z]", text):
        word = token.replace("’", "'").lower()
        if word in _PLAIN_WORDS or not word[0].isalpha():
            phrases.append([])
        else:
            phrases[-1].append(word)
    return list(dict.fromkeys(" ".join(words)[:60].strip() for words in phrases if words))[:4]


def _named_place(text: str) -> str | None:
    """A place the request names: a capitalized name after "in" or "near", or a known city in any case."""
    from .find_facts import known_place

    found = next(
        (
            match.group(1)
            for match in _LOCATION.finditer(text)
            if match.group(1).split()[0] not in _NOT_PLACES
        ),
        None,
    )
    return found or known_place(text)


def interpret(text: str, profile: dict[str, Any] | None, today: date) -> dict[str, Any]:
    """Editable filters from the request, with profile defaults labeled as such.

    The student's home town is never assumed to be where they want to work: only a
    place they name, or a region they chose in their screening profile, is used.
    Phrases like "fit my profile" or "for me" fill Interests from the profile, labeled so.
    """
    profile = profile or {}
    origins: dict[str, str] = {}
    notes: list[str] = []
    location = _named_place(text)
    if location:
        origins["location"] = "request"
    elif re.search(r"\bremote\b", text, re.I):
        location, origins["location"] = "Remote", "request"
    else:
        regions = [region["label"] for region in profile.get("location_regions") or []]
        if regions:
            location, origins["location"] = regions[0], "profile"
            notes.append(
                f"Using {regions[0]} from your opportunity profile. Change it if you want elsewhere."
            )
    term, note = resolve_term(text, today)
    if term:
        origins["term"] = "request"
    if note:
        notes.append(note)
    interests: list[str] = []
    named = re.search(r"\brelated to ([\w ,/+-]{3,80}?)(?:[.?!]|$| even| near| in )", text, re.I)
    if named and "my interests" not in named.group(1).lower():
        interests = [part.strip() for part in re.split(r",|/| and ", named.group(1)) if part.strip()]
        origins["interests"] = "request"
    elif _FROM_PROFILE.search(text) or not text.strip():
        interests = list(profile.get("interest_keywords") or [])[:12]
        if interests:
            origins["interests"] = "profile"
            notes.append("Interests come from your opportunity profile: " + ", ".join(interests) + ".")
    lowered = text.lower()
    category = next((word for word in _CATEGORIES if re.search(rf"\b{word}\b", lowered)), None)
    if not interests and category is None and not _FROM_PROFILE.search(text):
        # "audio internship" is about audio, though no other field says so.
        interests = _subjects(text, location)
        if interests:
            origins["interests"] = "request"
    kinds: list[str] = ["role"]
    if re.search(r"\bcompan(?:y|ies)\b|\bstartups?\b|\beven if\b|\bnot posted\b|\bprospects?\b", lowered):
        kinds.append("company")
    engagement = [kind for kind in ("internship", "co-op", "research", "fellowship") if kind in lowered]
    if re.search(r"\bintern\b", lowered) and "internship" not in engagement:
        engagement.insert(0, "internship")
    level: Literal["beginner"] | None = "beginner" if _BEGINNER.search(text) else None
    if level:
        origins["level"] = "request"
    filters = Filters(
        location=location,
        term=term,
        interests=interests,
        category=category,
        kinds=kinds,  # type: ignore[arg-type]
        engagement=engagement,
        level=level,
        smaller_companies=bool(re.search(r"\bsmall(?:er)?\s+compan|\bstartups?\b", lowered)),
        hands_on=bool(re.search(r"\bhands[- ]on\b", lowered)),
    )
    return {
        "filters": filters.model_dump(),
        "origins": origins,
        "notes": notes,
        "question": question_for(filters),
    }


def question_for(filters: Filters) -> str | None:
    """One question when the fields leave the search unclear, instead of running a blank search."""
    # A broad place ("California") is searched broadly; it is never asked about again.
    if filters.location is None:
        return "Where should I look? Name a city or region, or say remote."
    if not filters.interests and filters.category is None:
        return "What kind of work should I look for?"
    return None


# ---------- the corpus ----------


def _registrable(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if parts and parts[0] == "www":
        parts = parts[1:]
    if len(parts) > 2 and parts[-2] in {"co", "com", "ac", "org", "net", "edu"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def domain_of(url: str | None) -> str:
    if not url:
        return ""
    return _registrable(urlsplit(url).hostname or "")


def company_id(domain: str, name: str = "") -> str:
    """A company's stable ID: its website's domain, or its name when no website is known."""
    key = domain or "name:" + re.sub(r"\W+", " ", name.lower()).strip()
    return "co_" + hashlib.sha256(key.encode()).hexdigest()[:16]


def gated(url: str) -> bool:
    return domain_of(url) in GATED_DOMAINS


def _first(*values: Any) -> Any:
    return next((value for value in values if value not in (None, "", [])), None)


# An amount that is pay: a range, or one figure with its unit. "$500M in funding" is neither.
_FIGURE = r"\$?\s?\d[\d,.]*[kK]?\b(?:\s*USD)?"
_PER = r"\s*(?:(?:/|per|an)\s*(?:hour|hr|year|yr|month|week)\b|hourly|annually|yearly)"
_AMOUNT = re.compile(
    rf"(?:\$\s?\d[\d,.]*[kK]?|\b\d[\d,.]*[kK]?(?=\s*USD))\b(?:\s*USD)?"
    rf"(?:\s*(?:-|–|—|to)\s*{_FIGURE}(?:{_PER})?|{_PER})",
    re.I,
)


def _pay(text: Any) -> dict[str, Any] | None:
    """Pay only as the source states it, with its unit; nothing is estimated."""
    if not isinstance(text, str) or not text.strip():
        return None
    match = re.search(r"\b(?:per|an|/)\s*(hour|hr|year|yr|month|week)\b", text, re.I)
    unit = {"hr": "hour", "yr": "year"}.get(match.group(1).lower(), match.group(1).lower()) if match else None
    stated = text.strip()
    if len(stated) > 60:
        amount = _AMOUNT.search(stated)
        if amount is None:
            return None
        # A posting's whole pay paragraph: the amount it states, with its unit, is what a card shows.
        stated = amount.group(0).strip()
        if unit and not re.search(rf"\b(?:{unit}|{unit[0]}r)\b", stated, re.I):
            stated += f" per {unit}"
    return {"text": stated[:200], "unit": unit}


def role_result(candidate: dict[str, Any], *, origin: str) -> dict[str, Any]:
    provenance = [row for row in candidate.get("provenance") or [] if isinstance(row, dict)]
    official = _first(candidate.get("official_url"), candidate.get("canonical_url"))
    source_url = _first(*(row.get("source_url") for row in provenance), official)
    observed = _first(
        *(row.get("last_seen") for row in provenance),
        candidate.get("last_seen"),
        candidate.get("observed_at"),
    )
    state = candidate.get("application_state")
    if candidate.get("active") is False or state == "closed":
        opening = "closed"
    elif candidate.get("opening") in OPENING_STATES:
        opening = candidate["opening"]
    else:
        opening = "listed"
    employer = candidate.get("organization") or "Unknown organization"
    from .posting_dates import trusted_posted_date

    posted = candidate.get("posted_on") or trusted_posted_date(candidate, date.today())
    first_seen = _first(candidate.get("first_seen"), *(row.get("first_seen") for row in provenance))
    return {
        "id": candidate["opportunity_id"],
        "kind": "role",
        "origin": origin,
        "employer": employer,
        "company_id": company_id(domain_of(official), employer),
        "title": candidate.get("title") or "Untitled",
        "official_url": official,
        "source_url": source_url,
        "source": _first(*(row.get("source_id") for row in provenance), origin),
        "observed_at": observed,
        "evidence": {
            "location": {"value": candidate.get("location_text") or "unknown", "source": source_url},
            "size": {"value": candidate.get("company_size") or "unknown", "source": None},
            "work": {
                "value": (candidate.get("description_excerpt") or candidate.get("requirements_text") or "")[
                    :400
                ]
                or "unknown",
                "source": source_url,
            },
        },
        "term": candidate.get("season") or "unknown",
        "pay": _pay(candidate.get("compensation_text")),
        "deadline": candidate.get("stated_deadline") or candidate.get("deadline") or "unknown",
        "opening": opening,
        "engagement": candidate.get("engagement_type") or "unknown",
        "career_stage": candidate.get("career_stage"),
        "requirements_text": candidate.get("requirements_text") or "",
        "stale_since": candidate.get("stale_since"),
        # When it was posted, only from a source that states it; when the app first saw it is
        # kept apart and never shown as the posting date.
        "posted_date": str(posted)[:10] if posted else None,
        "first_seen": str(first_seen)[:10] if first_seen else None,
    }


def company_result(company: dict[str, Any], *, origin: str) -> dict[str, Any]:
    website = company.get("website") or company.get("official_url") or None
    name = company.get("name") or company.get("employer") or "Unknown company"
    return {
        "id": company.get("id")
        if str(company.get("id", "")).startswith("co_")
        else company_id(domain_of(website), name),
        "kind": "company",
        "origin": origin,
        "employer": name,
        "company_id": company_id(domain_of(website), name),
        "title": None,
        "official_url": website,
        "source_url": company.get("source_url") or website,
        "source": origin,
        "observed_at": company.get("observed_at"),
        "evidence": {
            "location": {"value": company.get("location") or "unknown", "source": company.get("source_url")},
            "size": {"value": company.get("size") or "unknown", "source": company.get("size_source")},
            "work": {
                "value": (company.get("work") or "")[:400] or "unknown",
                "source": company.get("work_source") or company.get("source_url"),
            },
        },
        "opening": company.get("opening") if company.get("opening") in OPENING_STATES else "unknown",
        "opening_reason": company.get("opening_reason"),
        "stale_since": company.get("stale_since"),
        "last_success": company.get("last_success"),
        "contact": company.get("contact"),
        "possible_roles": company.get("possible_roles") or [],
        "closed_roles": company.get("closed_roles") or [],
        "pages": company.get("pages") or [],
        "outreach_id": company.get("outreach_id"),
    }


class Corpus(BaseModel):
    """What a local search reads; tests pass a synthetic corpus."""

    roles: list[dict[str, Any]] = Field(default_factory=list)
    companies: list[dict[str, Any]] = Field(default_factory=list)


def workspace_corpus(root: Path) -> Corpus:
    from . import outreach
    from .adding import collected, with_added

    try:
        roles = with_added(root, collected(root))
    except WorkspaceStateError:
        roles = []
    companies = [
        {
            "name": company.name,
            "website": company.website,
            "location": company.location,
            "outreach_id": str(company.id),
            "origin": "outreach",
        }
        for company in outreach.load(root).companies
    ]
    from .posting_page import remembered_as_company

    companies += [
        {**item, "origin": "web"}
        for item in public_facts(root)["companies"].values()
        if remembered_as_company(item)
    ]
    return Corpus(roles=roles, companies=companies)


# ---------- matching ----------


def _words(value: str) -> list[str]:
    return [word for word in re.split(r"[^a-z0-9+#]+", value.lower()) if word]


def _location_terms(location: str) -> list[str]:
    # A city name, its common short form and its state or region, all matched as whole words.
    parts = [part.strip() for part in re.split(r",", location) if part.strip()]
    terms = [location.strip(), *parts]
    known = {"los angeles": ["la", "los angeles", "southern california", "socal"], "new york": ["nyc"]}
    for name, extra in known.items():
        if name in location.lower():
            terms += extra
    return list(dict.fromkeys(term.lower() for term in terms))


# A location that names no place: it doesn't say where the job is.
_NO_PLACE = re.compile(
    r"(?:our |company |main |corporate )?(?:hq|headquarters|office|on-?\s?site|in[- ]person|hybrid|flexible"
    r"|(?:multiple|various|several)(?: us| u\.s\.)? (?:locations|offices|sites)|tbd)",
)


@lru_cache(maxsize=20_000)
def location_match(location: str | None, text: str) -> str:
    """`match`, `mismatch` or `unknown` for a stated place against the requested one."""
    if not location:
        return "match"
    original = text or ""
    text = (text or "").lower().strip()
    if not text or text == "unknown" or _NO_PLACE.fullmatch(text):
        return "unknown"
    if location.lower() == "remote":
        return "match" if "remote" in text else "mismatch"
    from .find_facts import _california_parts, in_region, metro_of, metros_in, remote_elsewhere

    remote = "remote" in text and not remote_elsewhere(original)
    region = in_region(location, original)
    if region is not None:
        return "match" if region or remote else "mismatch"

    wanted = metro_of(location)
    if wanted:
        # A California metro: a city in the same metro counts (El Segundo or Long Beach is
        # Greater Los Angeles), and a place in another state never does ("Pasadena, TX").
        if wanted in metros_in(original) or remote:
            return "match"
        here = _california_parts(original).lower()
        southern = wanted != "Bay Area"
        regions = ("southern california", "socal") if southern else ("northern california", "norcal")
        if any(re.search(rf"(?<![a-z]){region}(?![a-z])", here) for region in regions):
            return "match"
        return "mismatch"
    if any(re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text) for term in _location_terms(location)):
        return "match"
    return "match" if remote else "mismatch"


def term_match(term: str | None, season: Any) -> str:
    if not term:
        return "match"
    if not isinstance(season, str) or not season or season == "unknown":
        return "unknown"
    wanted = term.lower().replace(" ", "-")
    return "match" if season.lower().replace(" ", "-") == wanted else "mismatch"


def interest_hits(interests: Iterable[str], *texts: Any) -> list[str]:
    body = " ".join(str(text or "") for text in texts).lower()
    hits = []
    for interest in interests:
        words = _words(interest)
        if words and all(re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", body) for word in words):
            hits.append(interest)
    return hits


def _role_text(candidate: dict[str, Any]) -> list[Any]:
    return [
        candidate.get("title"),
        candidate.get("requirements_text"),
        candidate.get("description_excerpt"),
        candidate.get("organization"),
    ]


# Roles without an interest keyword that may still reach the AI, so a large collection doesn't
# flood the run; the best of them by fit and recency stay.
UNMATCHED_ROLES = 150
# Roles one run saves and lists under All results.
KEPT_ROLES = 600


def local_search(
    filters: Filters,
    corpus: Corpus,
    *,
    dismissed: Iterable[str] = (),
    require_keyword: bool = True,
) -> dict[str, Any]:
    """Roles and companies in the workspace that fit the filters, with what was excluded and why.

    With `require_keyword` off (AI review available), a role without an interest keyword stays,
    marked `matched.keyword` false, so a role such as "Electronics Test Intern" for a hardware
    request can still reach the AI; keywords then affect only the order.
    """
    from .find_facts import role_type

    dismissed = set(dismissed)
    excluded: dict[str, int] = {}
    results: list[dict[str, Any]] = []
    seen_urls: dict[str, str] = {}
    seen_ids: set[str] = set()
    unmatched: list[dict[str, Any]] = []
    duplicates = 0

    def exclude(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    if "role" in filters.kinds:
        for candidate in corpus.roles:
            identifier = candidate.get("opportunity_id")
            if not isinstance(identifier, str):
                continue
            url = normalize_url(
                str(_first(candidate.get("official_url"), candidate.get("canonical_url")) or "")
            )
            if (
                identifier in seen_ids
                or (url and url in seen_urls)
                or candidate.get("duplicate_state")
                in {
                    "duplicate",
                    "probable-duplicate",
                }
            ):
                duplicates += 1
                continue
            seen_ids.add(identifier)
            if url:
                seen_urls[url] = identifier
            if identifier in dismissed:
                exclude("dismissed")
                continue
            result = role_result(candidate, origin="added" if candidate.get("added") else "collected")
            if result["opening"] == "closed" and not filters.include_closed:
                exclude("closed")
                continue
            place = location_match(filters.location, candidate.get("location_text") or "")
            if place == "mismatch":
                exclude("outside the location")
                continue
            if filters.engagement and candidate.get("engagement_type") not in {
                *filters.engagement,
                "unknown",
                None,
            }:
                exclude("another kind of opportunity")
                continue
            when = term_match(filters.term, candidate.get("season"))
            if when == "mismatch":
                exclude("another term")
                continue
            hits = interest_hits(filters.interests, *_role_text(candidate))
            category = bool(filters.category) and bool(
                interest_hits([filters.category or ""], *_role_text(candidate))
            )
            keyword = bool(hits or category or not (filters.interests or filters.category))
            if not keyword and require_keyword:
                exclude("no match for the interests")
                continue
            result["matched"] = {"interests": hits, "location": place, "term": when, "keyword": keyword}
            (results if keyword else unmatched).append(result)
        beginner = filters.level == "beginner" or bool(filters.engagement)
        ordered = spread(rank(unmatched))
        if beginner:
            ordered.sort(key=lambda result: role_type(result) == "experienced")
        results += ordered[:UNMATCHED_ROLES]
        if len(unmatched) > UNMATCHED_ROLES:
            excluded["no match for the interests"] = len(unmatched) - UNMATCHED_ROLES
    if "company" in filters.kinds:
        by_id: dict[str, dict[str, Any]] = {}
        for company in corpus.companies:
            result = company_result(company, origin=company.get("origin", "outreach"))
            if result["id"] in dismissed:
                exclude("dismissed")
                continue
            if result["id"] in by_id:
                # A company saved in Outreach and surfaced by a search is one company.
                by_id[result["id"]]["outreach_id"] = (
                    by_id[result["id"]]["outreach_id"] or result["outreach_id"]
                )
                duplicates += 1
                continue
            place = location_match(filters.location, result["evidence"]["location"]["value"])
            if place == "mismatch":
                exclude("outside the location")
                continue
            hits = interest_hits(filters.interests, result["evidence"]["work"]["value"], result["employer"])
            if filters.interests and not hits and result["origin"] != "outreach":
                exclude("no match for the interests")
                continue
            result["matched"] = {"interests": hits, "location": place, "term": "match"}
            by_id[result["id"]] = result
        results += by_id.values()
    return {"results": results, "excluded": excluded, "duplicates": duplicates}


def explain_empty(filters: Filters, counts: dict[str, int], excluded: dict[str, int]) -> str:
    """What was searched when nothing came back, so an empty list is never a silent answer."""
    if "role" in filters.kinds and not counts.get("roles"):
        return (
            "No roles are collected yet. Open All roles and press Check for new roles; the first check "
            "takes about 10 minutes."
        )
    looked = []
    if "role" in filters.kinds:
        looked.append(f"{counts.get('roles', 0)} collected or added roles")
    if "company" in filters.kinds:
        looked.append(f"{counts.get('companies', 0)} saved or surfaced companies")
    wanted = [
        value
        for value in (
            ", ".join(filters.interests) or filters.category,
            filters.location and f"near {filters.location}",
            filters.term,
        )
        if value
    ]
    text = "I searched " + " and ".join(looked or ["nothing"])
    if wanted:
        text += " for " + ", ".join(wanted)
    text += "."
    if excluded:
        text += (
            " Left out: " + ", ".join(f"{count} {reason}" for reason, count in sorted(excluded.items())) + "."
        )
    return text


# ---------- private state: runs, decisions and public facts ----------


def _file(root: Path, name: str, *, create: bool = False) -> Path:
    return state_file(root, FOLDER, name, create=create)


def public_facts(root: Path) -> dict[str, Any]:
    """Facts public pages stated, by company ID. No profile data or match is stored here."""
    return read_json(_file(root, "public.json"), {"companies": {}, "roles": {}})


def save_public_facts(root: Path, update: Callable[[dict[str, Any]], None]) -> None:
    with workspace_lock(root, "finder-public"):
        facts = public_facts(root)
        update(facts)
        atomic_json(_file(root, "public.json", create=True), facts)


def decisions(root: Path) -> dict[str, Any]:
    return read_json(_file(root, "decisions.json"), {"dismissed": {}, "surfaced": {}})


# Optional one-click reasons for a dismissal. Kept with the dismissal in the private workspace;
# nothing reads them yet.
DISMISS_REASONS = ("too-senior", "wrong-field", "too-far", "not-interested-in-company", "too-old", "other")
_KEEP = object()


def set_dismissed(root: Path, identifier: str, dismissed: bool, reason: Any = _KEEP) -> dict[str, Any]:
    """Dismiss or restore a result. A reason is optional, can be changed or cleared (None), and
    is stored beside the dismissal, so dismissals saved before reasons existed load as they are."""
    if not re.fullmatch(r"(?:opp|co)_[0-9a-f]{16,32}", identifier):
        raise WorkspaceStateError("Choose a result from the list.")
    if reason is not _KEEP and reason is not None and reason not in DISMISS_REASONS:
        raise WorkspaceStateError("Choose one of the listed reasons.")
    with workspace_lock(root, "finder-decisions"):
        state = decisions(root)
        reasons = state.setdefault("dismiss_reasons", {})
        if dismissed:
            state["dismissed"].setdefault(identifier, utc_now())
            if reason is not _KEEP:
                if reason is None:
                    reasons.pop(identifier, None)
                else:
                    reasons[identifier] = {"reason": reason, "at": utc_now()}
        else:
            state["dismissed"].pop(identifier, None)
            reasons.pop(identifier, None)
        atomic_json(_file(root, "decisions.json", create=True), state)
    return state


def remember_surfaced(root: Path, results: list[dict[str, Any]]) -> dict[str, bool]:
    """Remember surfaced companies and roles apart from saved ones; return which roles are new."""
    new: dict[str, bool] = {}
    now = utc_now()
    with workspace_lock(root, "finder-decisions"):
        state = decisions(root)
        surfaced = state.setdefault("surfaced", {})
        known = {key for key, entry in surfaced.items() if entry.get("searched")}
        for result in results:
            entry = surfaced.setdefault(result["company_id"], {"first_seen": now, "roles": []})
            entry["last_seen"] = now
            if result["kind"] == "role":
                new[result["id"]] = result["id"] not in entry["roles"] and result["company_id"] in known
                if result["id"] not in entry["roles"]:
                    entry["roles"].append(result["id"])
            entry["searched"] = True
        atomic_json(_file(root, "decisions.json", create=True), state)
    return new


def _run_path(root: Path, run_id: str, *, create: bool = False) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise WorkspaceStateError("That search can't be found. Start it again.")
    return state_file(root, FOLDER + "/runs", run_id + ".json", create=create)


def read_run(root: Path, run_id: str) -> dict[str, Any]:
    run = read_json(_run_path(root, run_id), {})
    if not run:
        raise WorkspaceStateError("That search can't be found. Start it again.")
    return run


def latest_find(root: Path) -> str | None:
    """The newest Find with a result, so reopening the app shows it again."""
    folder = state_file(root, FOLDER, "runs")
    files = sorted(folder.glob("find_*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in files[:5]:
        run = read_json(path, {})
        ready = run.get("status") in {"done", "partial"} or run.get("follow_up_pending")
        if run.get("flow") == "find" and ready:
            return str(run["id"])
    return None


_CANCELLED: set[str] = set()
_CANCEL_LOCK = threading.Lock()


# A run is saved by its own thread and by Cancel; neither may overwrite what the other just wrote.
_SAVE_LOCK = threading.Lock()


def cancel(root: Path, run_id: str) -> dict[str, Any]:
    with _SAVE_LOCK:
        run = read_run(root, run_id)
        if run["status"] == "running":
            with _CANCEL_LOCK:
                _CANCELLED.add(run_id)
            run["cancel_requested"] = True
            atomic_json(_run_path(root, run_id), run)
    return run


def cancelled(run_id: str) -> bool:
    with _CANCEL_LOCK:
        return run_id in _CANCELLED


def new_run(
    root: Path, request: SearchRequest, interpretation: dict[str, Any] | None = None
) -> dict[str, Any]:
    root, _metadata = require_workspace(root)
    run = {
        "id": "find_" + secrets.token_hex(8),
        "created_at": utc_now(),
        "status": "running",
        "mode": request.mode,
        "request_text": request.text,
        "filters": request.filters.model_dump(),
        "limits": request.limits.model_dump(),
        "origins": (interpretation or {}).get("origins", {}),
        "notes": (interpretation or {}).get("notes", []),
        "sources": {"local": {"status": "running"}},
        "results": [],
        "explanation": None,
        "usage": {"searches": 0, "pages": 0, "calls": 0},
        "trail": [],
    }
    if request.mode == "combined":
        run["sources"]["web"] = {"status": "waiting"}
    atomic_json(_run_path(root, run["id"], create=True), run)
    return run


def write_run(root: Path, run: dict[str, Any]) -> None:
    with _SAVE_LOCK:
        atomic_json(_run_path(root, run["id"]), run)


def rank(results: list[dict[str, Any]], today: date | None = None) -> list[dict[str, Any]]:
    """Hard conflicts last, then fit and recency together, then verified openings.

    Fit is the number of supported matches; recency adds one for a role posted this week and
    takes two from one posted more than a month ago, so a new poor fit doesn't outrank a strong
    fit from last week, and an equal fit posted recently comes first. An unknown posting date
    counts as neither new nor old. There is no match percentage: the order only reflects
    evidence the student can inspect.
    """
    from .posting_dates import age_days, recency_weight

    today = today or date.today()
    opening_order = {"verified-opening": 0, "listed": 1, "no-opening-found": 2, "unknown": 3, "closed": 4}

    def key(result: dict[str, Any]) -> tuple[Any, ...]:
        fit = result.get("fit") or {}
        recency = recency_weight(age_days(result.get("posted_date"), today))
        return (
            1 if fit.get("hard_conflicts") else 0,
            -(len(fit.get("supported") or []) + recency),
            opening_order.get(result.get("opening", "unknown"), 3),
            # Equal roles in a fixed order that favors no name: IDs start with the employer's.
            hashlib.sha256(result["id"].encode()).hexdigest(),
        )

    return sorted(results, key=key)


def spread(results: list[dict[str, Any]], cap: int = 6) -> list[dict[str, Any]]:
    """The same order with each employer's first `cap` ahead of everyone's rest, so a company with
    dozens of openings leaves room for the others when a list is cut."""
    counts: Counter[str] = Counter()
    first: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for result in results:
        employer = str(result.get("employer") or result["id"]).casefold()
        counts[employer] += 1
        (first if counts[employer] <= cap else rest).append(result)
    return first + rest


def _best(results: list[dict[str, Any]], filters: Filters) -> tuple[list[dict[str, Any]], int]:
    """The results a run keeps, in the order the AI would read them, and how many it leaves out.

    A state-wide search can match thousands of roles, and saving them all made each run tens of
    megabytes. The AI looks at 300.
    """
    from . import find_facts, find_review

    roles = [result for result in results if result["kind"] == "role"]
    if len(roles) <= KEPT_ROLES:
        return results, 0
    for result in roles:
        result["facts"] = find_facts.facts(result, filters)
    find_review.annotate(roles, filters)
    kept = {result["id"] for result in find_review.select_pool(roles, KEPT_ROLES, filters)}
    return (
        [result for result in results if result["kind"] != "role" or result["id"] in kept],
        len(roles) - len(kept),
    )


def search_local(
    root: Path,
    request: SearchRequest,
    run: dict[str, Any],
    *,
    corpus: Corpus | None = None,
    profile: dict[str, Any] | None = None,
    projects: list[dict[str, Any]] | None = None,
    require_keyword: bool = True,
) -> dict[str, Any]:
    """Search what's collected into an existing run, with each result's fit."""
    from .fit import explain

    corpus = corpus if corpus is not None else workspace_corpus(root)
    found = local_search(
        request.filters, corpus, dismissed=decisions(root)["dismissed"], require_keyword=require_keyword
    )
    for result in found["results"]:
        result["fit"] = explain(result, request.filters, profile, projects or [])
    run["results"], dropped = _best(rank(found["results"]), request.filters)
    if dropped:
        found["excluded"]["lower in the order"] = dropped
    run["excluded"] = found["excluded"]
    run["duplicates"] = found["duplicates"]
    run["sources"]["local"] = {
        "status": "ok",
        "roles": len(corpus.roles),
        "companies": len(corpus.companies),
        "checked_at": utc_now(),
    }
    run["explanation"] = (
        None
        if run["results"]
        else explain_empty(
            request.filters,
            {"roles": len(corpus.roles), "companies": len(corpus.companies)},
            found["excluded"],
        )
    )
    return run


def run_local(
    root: Path,
    request: SearchRequest,
    *,
    corpus: Corpus | None = None,
    profile: dict[str, Any] | None = None,
    projects: list[dict[str, Any]] | None = None,
    interpretation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A complete local-only search, saved as a run in the private workspace."""
    run = new_run(root, request, interpretation)
    search_local(root, request, run, corpus=corpus, profile=profile, projects=projects)
    if request.mode == "local":
        run["status"] = "done"
    write_run(root, run)
    return run


def metrics(run: dict[str, Any]) -> dict[str, Any]:
    """Observed counts for one run, each with its denominator. Nothing is extrapolated."""
    results = run.get("results") or []
    local = run.get("sources", {}).get("local", {})
    web = run.get("sources", {}).get("web", {})
    relevant = [result for result in results if (result.get("fit") or {}).get("supported")]
    cited = 0
    unsupported = 0
    for result in results:
        for item in (result.get("fit") or {}).get("items", []):
            if item["status"] == "supported" and item.get("posting_evidence"):
                cited += 1
        size = result["evidence"]["size"]
        # A stated fact must carry its source; an unsourced claim is counted, never hidden.
        if size["value"] != "unknown" and not size.get("source") and result.get("origin") == "web":
            unsupported += 1
        if result.get("opening") == "verified-opening" and not result.get("official_url"):
            unsupported += 1
        if result.get("pay") and not result.get("source_url"):
            unsupported += 1
    share = sum(1 for result in relevant if result.get("origin") == "web")
    return {
        "status": run.get("status"),
        "sources": {
            "local": {
                "status": local.get("status"),
                "roles": local.get("roles", 0),
                "companies": local.get("companies", 0),
            },
            "web": {
                "status": web.get("status", "not used"),
                "hits": web.get("hits", 0),
                "companies_read": web.get("companies_read", 0),
            },
        },
        "results": len(results),
        "relevant": f"{len(relevant)} of {len(results)}",
        "beyond_boards": f"{share} of {len(relevant)} relevant",
        "duplicates_combined": run.get("duplicates", 0),
        "cited_facts": cited,
        "unsupported_claims": unsupported,
        "calls": (run.get("usage") or {}).get("calls", 0),
        "elapsed_ms": web.get("elapsed_ms", 0),
    }
