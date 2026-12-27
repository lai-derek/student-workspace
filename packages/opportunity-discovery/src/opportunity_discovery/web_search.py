"""Bounded public web search for companies and roles beyond the collected boards (D2).

The searcher receives only an approved public request: the generic interest
keywords and role category the student confirmed and a coarse place. Queries are
built from that alone. The student's words, name, contact details, résumé and
projects never leave the workspace, and every payload is checked for them before it
is sent. Matching against the profile happens afterwards, privately (`fit.py`).

Exa is used for search and page contents (the December 9 design). Its API shape
follows Exa's public documentation; live behavior is unverified until an
authorized run. The key is saved in Settings → Web search, encrypted on this device
outside the workspace, or read from EXA_API_KEY (which overrides it), at the moment
of use; it is never written to the workspace. Settings → Web search explains once what
a search sends and its limits; after that, Find uses web search with no per-run
approval, and the outbound privacy check, the budget and Cancel still apply.

Untrusted pages are evidence only. A search snippet never verifies a vacancy: only
an official page that lists the role does. A company page read without an opening
is "No opening found in checked sources". A failed read is unknown, and the last
successful facts are kept, marked stale. Nothing here closes a posting, edits the
shipped source registry or writes to a third party.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

from student_workspace.state import WorkspaceStateError, atomic_json, read_json, utc_now, valid_url

from . import finder
from .adapters.githublist import clean_name
from .find_facts import metro_of, role_type, stated_location
from .finder import Filters, Limits, company_id, domain_of, gated
from .posting_dates import stated_posted_date
from .search_key import search_key

if TYPE_CHECKING:
    from .posting_page import Posting

SEARCH_URL = "https://api.exa.ai/search"
CONTENTS_URL = "https://api.exa.ai/contents"
ENV_KEY = "EXA_API_KEY"
TIMEOUT_SECONDS = 30.0
PRICE_NOTE = "This app doesn't show a price. Check Exa's current pricing before you turn on web search."
ATS_HOSTS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "workable.com",
    "smartrecruiters.com",
    "bamboohr.com",
    "recruitee.com",
    "gem.com",
    "pinpointhq.com",
    "breezy.hr",
    "teamtailor.com",
    "rippling.com",
)
PAGE_KINDS = (
    ("careers", re.compile(r"career|jobs?\b|join|hiring|work-with-us|openings|positions", re.I)),
    ("about", re.compile(r"about|company|team|who-we-are", re.I)),
    ("products", re.compile(r"product|solutions|services|technology|what-we-do", re.I)),
    ("contact", re.compile(r"contact|reach", re.I)),
)
# A role title ends in a role noun ("Analog Test Intern", "Test Engineer - Glendale"). Words like
# "engineering" or "research" alone describe a team or a subject, not a vacancy.
ROLE_NOUNS = frozenset(
    {
        "intern",
        "internship",
        "co-op",
        "coop",
        "engineer",
        "technician",
        "assistant",
        "associate",
        "apprentice",
        "apprenticeship",
        "fellow",
        "fellowship",
        "researcher",
        "scientist",
        "developer",
        "designer",
        "analyst",
        "specialist",
        "coordinator",
        "operator",
        "machinist",
        "programmer",
        "trainee",
    }
)
_HEADING_WORDS = re.compile(
    r"\b(?:our|we|us|team|teams|life|meet|join|department|departments|culture|values|benefits|perks|"
    r"about|why|how|what|who|people|careers|blog|news|privacy|cookies?|learn|stories|story|programs)\b",
    re.I,
)
_TITLE_SHAPE = re.compile(r"^[A-Z][\w ,/&()+.'-]{4,118}$")
_DETAILS = re.compile(
    r"\b(?:apply(?: now| by| here)?|location\s*:|full[- ]time|part[- ]time|contract|temporary|seasonal|"
    r"remote|hybrid|on[- ]site|in[- ]person|posted|deadline|closes|req(?:uisition)?\s*(?:id|#)|"
    r"per hour|/hr|stipend|salary|summer \d{4}|fall \d{4}|spring \d{4})\b|\$\d",
    re.I,
)
# A page or a line beside a title that says hiring has stopped. "Closes March 1" is a deadline, not this.
# A line in a role's own details that says hiring for it has stopped. "Closes March 1" is a
# deadline and "Open until filled" is still open, so neither counts; "Closed-loop" is a subject.
_CLOSED = re.compile(
    r"\b(?:closed|expired|no longer (?:accepting|available|open)|not accepting applications|"
    r"(?:has been|was|is now|now|already) filled|(?:position|role|job|opening) filled|"
    r"posting (?:has )?expired|"
    r"this (?:job|role|position) is closed)\b(?!-)|^\s*filled\s*\.?\s*$",
    re.I,
)
_STILL_OPEN = re.compile(
    r"\b(?:open|accepting applications|apply) until (?:filled|the role is filled)\b", re.I
)
# A careers page that says, in words, that nothing is open right now.
_NO_OPENINGS = re.compile(
    r"\b(?:no (?:current |open |available )?(?:internship |job |intern )?(?:openings?|positions?|"
    r"vacancies|roles|opportunities)(?: (?:at (?:this|the) (?:time|moment)|right now|currently))?|"
    r"(?:we are|we're) not (?:currently )?hiring|not hiring (?:at (?:this|the) (?:time|moment)|right now)|"
    r"no (?:positions|roles) (?:are )?(?:open|available))\b",
    re.I,
)
_REQ = re.compile(r"\breq(?:uisition)?\s*(?:id|#|no\.?|number)?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{2,20})\b", re.I)
# Why a company's opening status is what it is; the student sees one plain sentence for each.
OPENING_REASONS = {
    "listed": "A role is listed on the company's own careers page or hiring board.",
    "listed-elsewhere": "A role is listed on another website, not the company's own.",
    "no-openings-stated": "The careers page says there are no openings right now.",
    "none-found": "The checked pages list no roles.",
    "closed-only": "The only roles found are marked closed or filled.",
    "needs-check": "The careers page may name a role, but nothing shows it's open. Check the page.",
    "inaccessible": "The careers page couldn't be read, so openings are unknown.",
    "not-checked": "No careers page was found or read.",
    "stale": "The latest read failed; these are the facts from the last successful read.",
}
_MARKDOWN_LINK = re.compile(r"\[([^\]\n]{2,120})\]\((https?://[^)\s]+)\)")
_GENERIC_CONTACT = re.compile(
    r"\b((?:careers|jobs|hiring|recruiting|talent|hr|info|hello|contact|team|internships?)"
    r"@[a-z0-9-]+(?:\.[a-z0-9-]+)+)\b",
    re.I,
)
# Pay a role's own lines or posting state, with its unit.
_PAY = re.compile(
    r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:-|–|to)\s*\$?\s?\d[\d,]*(?:\.\d+)?)?\s*(?:/|per|an)\s*"
    r"(?:hour|hr|year|yr|month|week)\b",
    re.I,
)
_SIZE = re.compile(r"\b(\d[\d,]{0,6})\+?\s+(?:employees|people|team members|engineers)\b", re.I)
_STREET = re.compile(
    r"\b\d{1,6}\s+\w+(?:\s+\w+)?\s+(?:st|street|ave|avenue|rd|road|blvd|boulevard|dr|drive|ln|lane|way|ct)\b",
    re.I,
)


class SearchStop(Exception):
    """The provider stopped answering; `status` is what the student sees."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class PrivacyError(WorkspaceStateError):
    """A payload would have carried private information. Nothing was sent."""


Transport = Callable[[str, dict[str, str], dict[str, Any], float], tuple[int, Any]]


def http_transport(
    url: str, headers: dict[str, str], body: dict[str, Any], timeout: float
) -> tuple[int, Any]:
    import httpx

    try:
        response = httpx.post(url, headers=headers, json=body, timeout=timeout, follow_redirects=False)
    except httpx.TimeoutException:
        raise SearchStop("timeout", "Web search took too long to answer.") from None
    except httpx.HTTPError:
        raise SearchStop("unavailable", "Web search couldn't be reached.") from None
    try:
        payload = response.json()
    except ValueError:
        payload = None
    return response.status_code, payload


# ---------- settings and estimates ----------


EXPLANATION = (
    "When you press Find, Exa gets only the web searches: with AI connected, short searches the AI "
    "writes from your request, such as “small hardware companies Los Angeles internship”; without AI, "
    "searches the app builds from the fields. Exa never gets your request, your name, contact details, "
    "résumé or projects, and every search is checked for private details first; one that fails is "
    "left out. A run makes at most 8 searches and reads at most 10 companies' public pages, 100 calls "
    "in all, and Cancel stops it. Exa may charge for these calls under your key."
)
NOTICE_VERSION = "2026-12-22.2"


def settings(root: Path) -> dict[str, Any]:
    from .search_key import key_source

    # Web search is used in Find whenever a key is available, unless the student turned it off.
    saved = read_json(finder._file(root, "settings.json"), {"external_search": True})
    source = key_source(root)
    return {
        "external_search": bool(saved.get("external_search", True)),
        "configured": source is not None,
        "key_source": source,
        "provider": "Exa",
        "price_note": PRICE_NOTE,
        "explanation": EXPLANATION,
        **ai_notice(root),
    }


def ai_notice(root: Path) -> dict[str, Any]:
    """What Find sends to AI, and whether the student has seen this version of it.

    Find shows the notice before the first Find that would send the request to AI; the request
    goes to AI only once the notice has been shown.
    """
    from student_workspace.agent.opportunity_evaluation import NOTICE

    seen = read_json(finder._file(root, "ai-notice.json"), {}).get("version") == NOTICE_VERSION
    return {"ai_notice": NOTICE, "ai_notice_seen": seen}


def notice_seen(root: Path) -> None:
    atomic_json(
        finder._file(root, "ai-notice.json", create=True), {"version": NOTICE_VERSION, "seen_at": utc_now()}
    )


TEST_QUERY = "engineering internship"


def test_key(root: Path, transport: Transport | None = None) -> dict[str, Any]:
    """One small generic search to check the key works. It sends nothing about the student."""
    key = search_key(root)
    if not key:
        return {"ok": False, "message": "No key is saved yet."}
    payload = {"query": TEST_QUERY, "type": "auto", "numResults": 1}
    check_outbound(root, payload, private_markers(root))
    try:
        _provider_answer(
            *(transport or http_transport)(
                SEARCH_URL, {"x-api-key": key, "content-type": "application/json"}, payload, TIMEOUT_SECONDS
            )
        )
    except SearchStop as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": True, "message": "The key works."}


def set_external_search(root: Path, enabled: bool) -> dict[str, Any]:
    atomic_json(
        finder._file(root, "settings.json", create=True),
        {"external_search": enabled, "updated_at": utc_now()},
    )
    return settings(root)


def coarse_place(location: str | None) -> str | None:
    """A city, region or "remote" only. A street address or anything with digits is never sent."""
    if not location or re.search(r"\d", location) or len(location) > 40 or _STREET.search(location):
        return None
    return location.strip()


def build_queries(filters: Filters, limits: Limits) -> list[str]:
    """Generic queries from the approved keywords, category and coarse place only."""
    place = coarse_place(filters.location)
    category = filters.category or "engineering"
    suffix = f" {place}" if place and place.lower() != "remote" else (" remote" if place else "")
    kinds = []
    if "company" in filters.kinds:
        size = "small " if filters.smaller_companies else ""
        kinds.append(f"{size}{category} company")
    if "role" in filters.kinds:
        kinds.append(f"{(filters.engagement or ['internship'])[0]}")
    topics = filters.interests or [category]
    queries = [f"{topic} {kind}{suffix}" for topic in topics for kind in kinds]
    return list(dict.fromkeys(queries))[: limits.searches]


def exploration_queries(filters: Filters) -> list[tuple[str, str]]:
    """About two searches beyond the description, so the review can suggest something else.

    One looks for the same kind of role in the same area with no field limit (another field,
    such as consulting); the other for the same field over a wider area (another place, such as
    San Diego). Their results can only be "also worth a look", never matches.
    """
    from .find_facts import metro_of

    if "role" not in filters.kinds:
        return []
    kind = (filters.engagement or ["internship"])[0]
    level = "entry level " if filters.level == "beginner" and kind not in {"internship", "co-op"} else ""
    place = coarse_place(filters.location)
    queries: list[tuple[str, str]] = []
    if place and place.lower() != "remote":
        queries.append((f"{level}{kind} {place}", "explore-field"))
    topic = (filters.interests or [filters.category or ""])[0]
    if topic:
        wider = "California" if metro_of(place) else None
        queries.append((f"{topic} {kind}" + (f" {wider}" if wider else ""), "explore-area"))
    return queries[:2]


def estimate(filters: Filters, limits: Limits) -> dict[str, Any]:
    queries = build_queries(filters, limits)
    return {
        "queries": queries,
        "searches": len(queries),
        "results_per_search": limits.hits_per_search,
        "companies_read": limits.companies,
        "pages_per_company": limits.pages_per_company,
        "most_calls": min(
            limits.tool_calls, len(queries) + limits.companies * (1 + limits.pages_per_company)
        ),
        "sent": "Only the queries above. No name, contact details, résumé, projects or your own words.",
        "price": None,
        "price_note": PRICE_NOTE,
    }


# ---------- the outbound privacy check ----------


def private_markers(root: Path, request_text: str = "") -> list[str]:
    """Values that must never appear in an outbound payload."""
    from student_workspace import reusable_facts

    markers: list[str] = []
    try:
        facts = reusable_facts.lookup(root)
    except WorkspaceStateError:
        facts = {}
    for key in ("given_name", "family_name", "linkedin", "github", "portfolio"):
        value = facts.get(key, "").strip()
        if len(value) >= 3:
            markers.append(value)
    if len(request_text.strip()) >= 25:
        markers.append(request_text.strip())
    return markers


def check_outbound(root: Path, payload: dict[str, Any], markers: list[str]) -> None:
    """Refuse a payload that carries private information. It is checked before every send."""
    from student_workspace.agent.privacy import Redactor, clean_text

    text = json.dumps(payload, ensure_ascii=False)
    lowered = text.lower()
    for marker in markers:
        if re.search(rf"(?<![\w]){re.escape(marker.lower())}(?![\w])", lowered):
            raise PrivacyError("The search would have included private information, so nothing was sent.")
    if _STREET.search(text):
        raise PrivacyError("The search would have included an address, so nothing was sent.")
    try:
        redactor = Redactor(root, fail_closed=True)
    except WorkspaceStateError:
        raise PrivacyError("Your saved details couldn't be checked, so nothing was sent.") from None
    if redactor.text(text) != text or clean_text(text) != text:
        raise PrivacyError("The search would have included private information, so nothing was sent.")


# ---------- pages ----------


@dataclass
class Page:
    url: str
    status: str  # ok, failed, skipped
    text: str = ""
    links: list[str] = field(default_factory=list)
    read_at: str = ""
    kind: str = "home"
    reason: str = ""
    # Link text and target, when the page gave them, so a title can be tied to its own posting.
    anchors: list[tuple[str, str]] = field(default_factory=list)
    # The page's own structured posting (JSON-LD JobPosting: title and hiring organization), only
    # when the page holds exactly one, so it can't belong to another opening.
    posting: dict[str, str | None] | None = None
    # What the page says when a search result is one posting's page (`posting_page.read`).
    single: Posting | None = None


class _Links(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__()
        self.base = base
        self.links: list[str] = []
        self.text: list[str] = []
        self.anchors: list[tuple[str, str]] = []
        self._skip = 0
        self._href: str | None = None
        self._anchor: list[str] = []
        self._json: list[str] | None = None
        self.json_ld: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and (dict(attrs).get("type") or "").lower() == "application/ld+json":
            self._json = []
        if tag in {"script", "style", "noscript"}:
            self._skip += 1
        href = dict(attrs).get("href") if tag == "a" else None
        if href:
            self.links.append(urljoin(self.base, href))
            self._href, self._anchor = urljoin(self.base, href), []

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json is not None:
            self.json_ld.append("".join(self._json))
            self._json = None
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1
        if tag == "a" and self._href:
            text = " ".join(self._anchor).strip()
            if text:
                self.anchors.append((text, self._href))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._json is not None:
            self._json.append(data)
        if not self._skip and data.strip():
            self.text.append(data.strip())
            if self._href:
                self._anchor.append(data.strip())


def page_from_html(url: str, html: str) -> Page:
    parser = _Links(url)
    parser.feed(html)
    page = Page(url, "ok", "\n".join(parser.text), parser.links, utc_now())
    page.anchors = parser.anchors
    page.posting = _job_posting(parser.json_ld)
    return page


def _job_posting(blocks: list[str]) -> dict[str, str | None] | None:
    """The page's one JobPosting: its title and hiring organization. None when there's no posting or
    more than one, since a second posting's details could be taken for the first's."""
    found: list[dict[str, Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            kinds = value.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if "JobPosting" in kinds:
                found.append(value)
            for key in ("@graph", "itemListElement", "item"):
                if key in value:
                    walk(value[key])

    for block in blocks:
        try:
            walk(json.loads(block))
        except ValueError:
            continue
    if len(found) != 1:
        return None
    posting = found[0]
    organization = posting.get("hiringOrganization")
    name = organization.get("name") if isinstance(organization, dict) else organization
    title = posting.get("title")
    return {
        "title": (clean_name(title) or "")[:120] or None if isinstance(title, str) else None,
        "employer": _employer(name) if isinstance(name, str) else None,
    }


def page_from_text(url: str, text: str, kind: str) -> Page:
    """A page read as text; Markdown links in it keep their text so titles can be tied to postings."""
    anchors = [(match.group(1).strip(), match.group(2)) for match in _MARKDOWN_LINK.finditer(text)]
    plain = _MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    return Page(url, "ok", plain, [target for _text, target in anchors], utc_now(), kind, anchors=anchors)


Reader = Callable[[str], Page]


def safe_reader(root: Path) -> Reader:
    """Read one public page through the collector's safe fetch boundary (robots, size and host checks)."""
    from .config import load_workspace_config
    from .http_client import Fetcher

    cfg, errors = load_workspace_config(root)
    if errors:
        raise WorkspaceStateError("configuration errors: " + "; ".join(errors))
    cfg.fetch.max_retries = min(cfg.fetch.max_retries, 1)

    def read(url: str) -> Page:
        if gated(url):
            return Page(url, "skipped", reason="This site needs a sign-in, so it isn't read.")
        fetcher = Fetcher(cfg)
        try:
            outcome = fetcher.fetch(url, use_cache_fallback=False)
        finally:
            fetcher.close()
        if not outcome.ok or not outcome.text:
            return Page(url, "failed", reason=outcome.error or f"status {outcome.status}", read_at=utc_now())
        return page_from_html(outcome.final_url or url, outcome.text)

    return read


def page_kind(url: str) -> str:
    path = urlsplit(url).path
    if any(host in (urlsplit(url).hostname or "") for host in ATS_HOSTS):
        return "careers"
    for kind, pattern in PAGE_KINDS:
        if pattern.search(path):
            return kind
    return "home" if path in {"", "/"} else "other"


def choose_links(home: str, links: list[str], limit: int) -> list[str]:
    """About, products, careers, contact and hiring-board links, chosen explicitly; no crawl."""
    domain = domain_of(home)
    chosen: dict[str, str] = {}
    for link in links:
        if not valid_url(link) or gated(link):
            continue
        host = urlsplit(link).hostname or ""
        own = domain_of(link) == domain
        ats = any(host == ats_host or host.endswith("." + ats_host) for ats_host in ATS_HOSTS)
        if not (own or ats):
            continue
        kind = page_kind(link)
        if kind in {"careers", "about", "products", "contact"} and kind not in chosen:
            chosen[kind] = link.split("#")[0]
    order = ["careers", "about", "products", "contact"]
    return [chosen[kind] for kind in order if kind in chosen][: max(0, limit - 1)]


def role_title(line: str) -> bool:
    """A line shaped like a vacancy's title: it ends in a role noun and isn't a team or culture heading."""
    line = line.strip()
    if not _TITLE_SHAPE.match(line) or _HEADING_WORDS.search(line) or line.endswith((".", ":", "!", "?")):
        return False
    framed = _APPLICATION_FRAME.match(line)
    if framed:
        return role_title(framed["title"].strip())
    head = re.split(r"\s+[-–|·]\s+|,|\(", line)[0].strip()
    words = head.lower().split()
    # A bare one-word label ("Intern", "Engineer") is a job type beside the title, not a title. With
    # something after it, it is one: "Intern, Hardware Engineering", "Engineer, Propulsion".
    if len(line.split()) < 2:
        return False
    return 1 <= len(words) <= 8 and words[-1] in ROLE_NOUNS


# Hiring boards host many employers' postings; the board is a source, never the employer.
BOARD_LABELS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "ashbyhq.com": "Ashby",
    "myworkdayjobs.com": "Workday",
    "workable.com": "Workable",
    "smartrecruiters.com": "SmartRecruiters",
    "bamboohr.com": "BambooHR",
    "recruitee.com": "Recruitee",
    "gem.com": "Gem",
    "pinpointhq.com": "Pinpoint",
    "breezy.hr": "Breezy",
    "teamtailor.com": "Teamtailor",
    "rippling.com": "Rippling",
}
# Boards that give each employer a subdomain ("acme.recruitee.com") rather than a path.
_SUBDOMAIN_BOARDS = frozenset(
    {"bamboohr.com", "recruitee.com", "pinpointhq.com", "breezy.hr", "teamtailor.com", "myworkdayjobs.com"}
)
# A board's page title for one posting: "Job Application for Hardware Intern, Summer 2027 at Acme".
_APPLICATION_FRAME = re.compile(
    r"^(?:job application for|application for|apply(?: now)? (?:for|to))\s+(?P<title>.+?)\s+at\s+"
    r"(?P<employer>[^|·–—]+?)\s*(?:\s[|·–—-]\s.*)?$",
    re.I,
)
_AT_EMPLOYER = re.compile(r"^(?P<title>.+?)\s+(?:@|at)\s+(?P<employer>.+)$")
_GENERIC_SEGMENT = re.compile(
    r"^(?:(?:current |open )?(?:careers?|jobs?|openings|positions|opportunities)(?: page)?|job board|home|"
    r"welcome|apply|apply now|join us|work with us)$",
    re.I,
)
_CAREERS_WORDS = re.compile(r"^(?:careers?|jobs?) (?:at|@) |\s+(?:careers?|jobs?)$", re.I)
# Whose site it is, not who hires: an investor's board, or a school's career center.
_LISTING_SITE = re.compile(r"\bjob board$|\bcareer (?:development )?(?:office|center|services)\b", re.I)
# Title segments that say where, when or how a role is, or which page this is, never who hires.
_PAGE_NAME = re.compile(
    r"^(?:about(?: us)?|contact(?: us)?|team|our team|leadership|company|home(?: ?page)?|blog|news|"
    r"press|products?|solutions|services|technology|privacy(?: policy)?|terms(?: of (?:use|service))?|"
    r"faq|support|search(?: results)?|locations?|benefits|culture|life at .+)$",
    re.I,
)
_TERM = re.compile(
    r"^(?:(?:summer|fall|autumn|winter|spring)(?:\s*/\s*(?:summer|fall|autumn|winter|spring))?"
    r"(?: (?:19|20)\d{2})?|(?:19|20)\d{2}(?:\s*[-–/]\s*(?:19|20)?\d{2})?|"
    r"(?:summer|fall|winter|spring) (?:term|semester|quarter)|new grad(?:uate)?)$",
    re.I,
)
_JOB_TYPE = re.compile(
    r"^(?:full[- ]?time|part[- ]?time|contract(?:or)?|temporary|temp|seasonal|permanent|paid|unpaid|"
    r"on[- ]?site|onsite|in[- ]?office|in[- ]?person|hybrid|remote(?: \(.*\)| - .*| or .*)?|"
    r"fully remote|anywhere|entry[- ]level|internship|co-?op|apprenticeship|req(?:uisition)?\b.*|"
    r"job id\b.*|#?\d[\w-]*)$",
    re.I,
)
_COUNTRY = re.compile(
    r"^(?:united states(?: of america)?|usa|u\.s\.a?\.?|us|canada|uk|united kingdom)$", re.I
)
_PLACE_STATE = re.compile(
    r"^[A-Z][A-Za-z.' -]{1,40},\s*(?!(?i:inc|llc|ltd|corp|co|corporation|company|gmbh|lp|llp|pbc|plc)\b)"
    r"(?:[A-Z]{2}|[A-Z][a-z]+(?: [A-Z][a-z]+)?)(?:,\s*[A-Za-z .]+)?$"
)


def _not_an_employer(segment: str) -> bool:
    """Whether a title segment is a place, term, job type or page name rather than an employer."""
    from .find_facts import METROS

    text = segment.strip()
    lowered = text.lower()
    if _PAGE_NAME.match(text) or _TERM.match(text) or _JOB_TYPE.match(text) or _COUNTRY.match(text):
        return True
    if _PLACE_STATE.match(text):
        return True
    return any(lowered == name for names in METROS.values() for name in names)


def role_shaped(text: str) -> bool:
    """Whether a phrase names a role rather than an employer: it ends in a role noun."""
    head = re.split(r",|\(", text)[0].strip()
    words = head.lower().split()
    return bool(words) and words[-1].strip(".:") in ROLE_NOUNS


def _employer(text: str | None) -> str | None:
    """An employer's name as a page states it, or None when what's there isn't one."""
    name = " ".join(str(text or "").split()).strip(" #|·–—-")
    name = re.sub(r"\s*\((?:confidential|stealth)\)$", "", _CAREERS_WORDS.sub("", name), flags=re.I).strip()
    name = re.sub(r"^About\s+(?=\S)", "", name)  # "About Acme" titles Acme's own page.
    if "…" in name or _LISTING_SITE.search(name):
        return None
    if not 2 <= len(name) <= 60 or _GENERIC_SEGMENT.match(name) or role_shaped(name):
        return None
    if _not_an_employer(name):
        return None
    if name.lower() in {label.lower() for label in BOARD_LABELS.values()}:
        return None
    if re.fullmatch(r"[A-Za-z0-9]+(?:-[a-z0-9]+){2,}", name):
        # A web address's spelling ("acme-robotics-inc"), which some job sites state as the name.
        return " ".join(word.capitalize() for word in name.split("-"))
    return name


def branded(text: str) -> tuple[str | None, str | None]:
    """The role title and employer a page or link title states, each None when it doesn't.

    "Job Application for Hardware Intern at Acme" is a board's title for Acme's posting;
    "Avionics Engineering Internship - Acme Space" names a role, then its employer; "Acme | Careers"
    names only the employer. A segment shaped like a role is never taken for the employer.
    """
    text = " ".join(str(text or "").split()).strip("# ")
    if not text:
        return None, None
    framed = _APPLICATION_FRAME.match(text)
    if framed:
        return framed["title"].strip(), _employer(framed["employer"])
    from .posting_page import role_at

    whole = role_at(re.split(r"\s+[|·]\s+", text)[0])
    if whole:
        return whole
    segments = [segment.strip() for segment in re.split(r"\s+[|·–—-]\s+", text) if segment.strip()]
    for segment in segments:
        # "Hardware Intern @ Acme" or "Hardware Intern at Acme": a role, then its employer.
        at = _AT_EMPLOYER.match(segment)
        if at and role_shaped(at["title"]) and _employer(at["employer"]):
            return at["title"].strip(), _employer(at["employer"])
    title = next((segment for segment in segments if role_shaped(segment)), None)
    employers = [
        name for segment in segments if not role_shaped(segment) for name in [_employer(segment)] if name
    ]
    return title, employers[0] if employers else None


def board_of(url: str) -> str | None:
    """The hiring board's registrable host when the link is on one."""
    host = (urlsplit(url).hostname or "").lower()
    return next((name for name in BOARD_LABELS if host == name or host.endswith("." + name)), None)


def board_key(url: str) -> str | None:
    """Which employer's space on a hiring board a link is in ("greenhouse.io/acme"), so two
    employers on one board stay two companies. None when the link isn't on a board."""
    from .single import parse_link

    board = board_of(url)
    if board is None:
        return None
    parts = urlsplit(url)
    org = parse_link(url).org
    if not org and board in _SUBDOMAIN_BOARDS:
        org = (parts.hostname or "").split(".")[0]
    if not org:
        first = parts.path.strip("/").split("/")[0]
        org = first or (parts.hostname or "").split(".")[0]
    return f"{board}/{org.lower()}"


def board_home(url: str) -> str | None:
    """The employer's own page on a hiring board, such as https://job-boards.greenhouse.io/acme."""
    key = board_key(url)
    if key is None:
        return None
    parts = urlsplit(url)
    org = key.split("/", 1)[1]
    if (parts.hostname or "").lower().split(".")[0] == org:
        return f"{parts.scheme}://{parts.hostname}/"
    return f"{parts.scheme}://{parts.hostname}/{org}"


def employer_on(pages: list[Page]) -> str | None:
    """The employer the pages themselves state: a single JobPosting's hiring organization, then
    a board's application title. None when they're silent or disagree."""
    named = {
        page.posting["employer"]
        for page in pages
        if page.status == "ok" and page.posting and page.posting["employer"]
    }
    if len(named) == 1:
        return named.pop()
    if named:
        return None
    framed = {
        employer
        for page in pages
        if page.status == "ok"
        for line in page.text.splitlines()[:40]
        if _APPLICATION_FRAME.match(" ".join(line.split()).strip("# "))
        for employer in [branded(line)[1]]
        if employer
    }
    return framed.pop() if len(framed) == 1 else None


def _space_of(url: str, employer: str) -> bool:
    """Whether a hiring board's link is in this employer's space there."""
    from .posting_page import belongs_to

    space = (board_key(url) or "/").split("/", 1)[1]
    return bool(space) and belongs_to(f"https://{_slug(space)}.invalid/", employer)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _ats(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in ATS_HOSTS)


def _posting_link(title: str, page: Page, seen: int = 0) -> tuple[str, str] | None:
    """The title's own posting link, from its link text or a link whose path names it.

    `seen` counts earlier lines with the same title, so a second requisition with the same title is
    tied to the second link that carries it, not the first one again.
    """
    own = [
        url
        for text, url in page.anchors
        if text.strip().lower() == title.lower() and url.rstrip("/") != page.url.rstrip("/")
    ]
    if not own:
        slug = _slug(title)
        own = [url for url in page.links if len(slug) >= 8 and slug in _slug(urlsplit(url).path)]
    own = list(dict.fromkeys(own))
    if not own:
        return None
    url = own[min(seen, len(own) - 1)]
    return url, "job-board" if _ats(url) else "posting-link"


def _text_page(url: str, text: str, links: list[str]) -> Page:
    page = page_from_text(url, text, page_kind(url))
    page.links = list(dict.fromkeys([*page.links, *links]))
    return page


def _closed(line: str) -> bool:
    return bool(_CLOSED.search(line)) and not _STILL_OPEN.search(line)


DETAIL_LINES = 3


def _single_role(page: Page, posting: Posting) -> dict[str, Any]:
    """The one role a posting's page holds, with everything its own page states."""
    evidence = "details" if posting.stated else None
    if posting.third_party:
        evidence = "third-party"
    elif _ats(page.url):
        evidence = "job-board"
    return {
        "title": posting.title,
        "employer": posting.employer,
        "url": page.url,
        "page": page.url,
        "evidence": evidence,
        "requisition": posting.requisition,
        "closed": posting.closed,
        "location": posting.location,
        "pay": posting.pay,
        "posted": posting.posted,
        "work": posting.work,
        "requirements_text": requirements_section(page.text) or None,
        "requirements_source": page.url,
        "requirements_read_at": page.read_at,
    }


def roles_on(page: Page) -> list[dict[str, Any]]:
    """Role titles on a careers page, each with the structural evidence that it is a vacancy.

    `evidence` is `posting-link` (it links to its own posting), `job-board` (the page or link is a
    known hiring board), `details` (apply, location or job-type details sit beside it) or None. A
    title with no evidence is only a possible opening and never verifies one.

    Each role's details are the few lines after its title and before the next title, so one
    role's status, requisition number or details never pass to another. `closed` is true when the
    title or its own details say the role is closed or filled. Two requisitions that share a title
    stay two roles when their own links or requisition numbers differ.
    """
    from .posting_page import role_at

    if page.single and page.status == "ok":
        return [_single_role(page, page.single)]
    if page.kind != "careers" or page.status != "ok":
        return []
    # A Markdown heading's marks aren't part of the title it holds.
    lines = [
        line.strip().lstrip("#").strip()
        for line in page.text.splitlines()
        if line.strip().lstrip("#").strip()
    ]
    titles = [index for index, line in enumerate(lines) if role_title(line)]
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for position, index in enumerate(titles):
        line = lines[index]
        following = titles[position + 1] if position + 1 < len(titles) else len(lines)
        own = lines[index + 1 : min(following, index + 1 + DETAIL_LINES)]
        # The line before the first title can describe it ("Location: Pasadena"); a line before a
        # later title belongs to the role above it.
        before = [lines[index - 1]] if position == 0 and index > 0 else []
        link = _posting_link(line, page, len([key for key in found if key[0] == line]))
        details = any(_DETAILS.search(near) for near in [*before, *own])
        req = next((match.group(1) for near in own for match in [_REQ.search(near)] if match), None)
        closed = _closed(line) or any(_closed(near) for near in own)
        place = stated_location("\n".join([*before, *own]))
        pay = next((match.group(0) for near in own for match in [_PAY.search(near)] if match), None)
        url: str = page.url
        evidence: str | None = None
        if link:
            url, evidence = link
        elif _ats(page.url):
            evidence = "job-board"
        elif details:
            evidence = "details"
        key = (line, url, req or "")
        if key in found:
            continue
        title, stated = branded(line) if _APPLICATION_FRAME.match(line) else role_at(line) or (line, None)
        found[key] = {
            "title": clean_name(title) or line,
            "employer": stated,
            "url": url,
            "page": page.url,
            "evidence": evidence,
            "requisition": req,
            "closed": closed,
            "location": place,
            "pay": pay,
        }
    roles = list(found.values())
    posting = page.posting
    # A posting page is one role, whatever lines name it (its browser title and its heading): keep
    # one, with the page's own structured title and employer. Roles linking elsewhere stay.
    if posting and posting.get("title"):
        same: list[dict[str, Any]] = [
            item for item in roles if item["url"].rstrip("/") == page.url.rstrip("/")
        ]
        if not same and len(roles) == 1:
            same = roles
        if same:
            chosen = same[0]
            chosen["title"] = posting["title"]
            chosen["employer"] = posting.get("employer") or next(
                (item["employer"] for item in same if item.get("employer")), None
            )
            for item in same[1:]:
                chosen["requisition"] = chosen["requisition"] or item["requisition"]
                chosen["location"] = chosen["location"] or item["location"]
                chosen["pay"] = chosen["pay"] or item["pay"]
                chosen["evidence"] = chosen["evidence"] or item["evidence"]
                chosen["closed"] = chosen["closed"] or item["closed"]
            merged = {id(item) for item in same[1:]}
            roles = [item for item in roles if id(item) not in merged]
    return roles[:20]


def company_facts(name: str | None, home: str, pages: list[Page], filters: Filters) -> dict[str, Any]:
    """What the company's own pages state. Size, pay and hiring are never estimated.

    On a hiring board, the company is the employer's space there (`board_key`), and its name is
    only what the pages or titles state; the board itself is never the employer."""
    read = [page for page in pages if page.status == "ok"]
    text = "\n".join(page.text for page in read)
    careers = [page for page in read if page.kind == "careers" or page.single]
    found = [role for page in careers for role in roles_on(page)]
    open_roles = [role for role in found if not role["closed"]]
    verified = [role for role in open_roles if role["evidence"]]
    possible = [role for role in open_roles if not role["evidence"]]
    closed = [role for role in found if role["closed"]]
    failed = any(page.status == "failed" for page in pages)
    careers_unread = [page for page in pages if page.kind == "careers" and page.status != "ok"]
    says_none = any(_NO_OPENINGS.search(page.text) for page in careers)
    if verified and all(role["evidence"] == "third-party" for role in verified):
        opening, reason = "listed", "listed-elsewhere"
    elif verified:
        opening, reason = "verified-opening", "listed"
    elif possible and not says_none:
        # A role-like line with nothing around it that shows a vacancy: the page needs a look.
        opening, reason = "unknown", "needs-check"
    elif careers and says_none:
        opening, reason = "no-opening-found", "no-openings-stated"
    elif closed and careers:
        opening, reason = "no-opening-found", "closed-only"
    elif careers:
        # The careers page itself was read and lists no role.
        opening, reason = "no-opening-found", "none-found"
    elif careers_unread:
        opening, reason = "unknown", "inaccessible"
    elif read and not failed:
        # Every chosen page was read and none lists a role, but none was a careers page.
        opening, reason = "no-opening-found", "none-found"
    else:
        opening, reason = "unknown", "inaccessible" if failed else "not-checked"
    size = _SIZE.search(text)
    contact = next((match.group(1).lower() for match in _GENERIC_CONTACT.finditer(text)), None)
    about = next((page for page in read if page.kind in {"about", "products", "home"}), None)
    location = "unknown"
    if filters.location and finder.location_match(filters.location, text) == "match":
        location = filters.location
    # A page on somebody else's site says nothing about the employer's own website.
    elsewhere = bool(pages) and all(page.single and page.single.third_party for page in pages)
    key = "" if elsewhere else board_key(home) or domain_of(home)
    # What the pages themselves state (a JobPosting's hiring organization) wins over a search title.
    name = employer_on(pages) or name
    return {
        "id": company_id(key, name or (pages[0].url if elsewhere else "")),
        "name": name,
        "board": BOARD_LABELS.get(board_of(home) or ""),
        "website": None if elsewhere else home,
        "domain": key,
        "location": location,
        "work": (about.text if about else text)[:600],
        "work_source": about.url if about else None,
        "size": size.group(0) if size else "unknown",
        "size_source": next((page.url for page in read if size and size.group(0) in page.text), None),
        "opening": opening,
        "opening_reason": reason,
        "roles": [
            {
                field: role.get(field)
                for field in (
                    "title",
                    "employer",
                    "url",
                    "evidence",
                    "requisition",
                    "location",
                    "pay",
                    "posted",
                    "work",
                    "requirements_text",
                    "requirements_source",
                    "requirements_read_at",
                )
                if field in role
            }
            for role in verified
        ],
        "possible_roles": [role["title"] for role in possible],
        "closed_roles": [{key: role[key] for key in ("title", "url")} for role in closed],
        "contact": {
            "email": contact,
            "source": next(p.url for p in read if contact and contact in p.text.lower()),
        }
        if contact
        else None,
        "pages": [
            {
                "url": page.url,
                "kind": page.kind,
                "status": page.status,
                "read_at": page.read_at,
                "reason": page.reason,
            }
            for page in pages
        ],
        "observed_at": utc_now(),
        "source_url": pages[0].url if elsewhere else home,
    }


MAX_REQUIREMENTS = 4000
_BULLET = re.compile(r"^\s*[-•*]\s+")
# A bullet that asks something of the applicant, for a posting that lists them under no heading.
_ASKS = re.compile(
    r"\b(?:degree|bachelor|pursuing|enrolled|majoring|experience|proficien\w+|familiar\w*|gpa)\b", re.I
)


def requirements_section(text: str) -> str:
    """The posting's own qualifications, from their first heading to the next unrelated one; empty
    when it has none. A posting that lists them under no heading gives its own bullets.

    A role's requirements come only from its own posting. A company page, a search snippet or a
    careers heading never supplies them.
    """
    from .fit import requirement_heading, unrelated_heading

    lines = (text or "").splitlines()
    start = next((at for at, line in enumerate(lines) if requirement_heading(line)), None)
    if start is None:
        start = next(
            (at for at, line in enumerate(lines) if _BULLET.match(line) and _ASKS.search(line)), None
        )
    if start is None:
        return ""
    end = next((at for at in range(start + 1, len(lines)) if unrelated_heading(lines[at])), len(lines))
    return "\n".join(lines[start:end])[:MAX_REQUIREMENTS].strip()


def _read_postings(
    root: Path,
    company: dict[str, Any],
    *,
    meter: Meter,
    transport: Transport,
    headers: dict[str, str],
    markers: list[str],
    limits: Limits,
) -> None:
    """Read verified roles' own postings, within the run's budget, for their stated requirements."""
    wanted = [
        role["url"]
        for role in company["roles"]
        if role["url"] not in {page["url"] for page in company["pages"]} and not gated(role["url"])
    ][:3]
    if not wanted:
        return
    try:
        meter.take("page")
        payload = {"urls": wanted, "text": {"maxCharacters": limits.excerpt_chars}}
        check_outbound(root, payload, markers)
        status, body = transport(CONTENTS_URL, headers, payload, TIMEOUT_SECONDS)
        got = {
            item.get("url"): str(item.get("text") or "")
            for item in (_provider_answer(status, body).get("results") or [])
            if isinstance(item, dict)
        }
    except SearchStop:
        return  # requirements stay missing; the opening itself is unchanged
    now = utc_now()
    for role in company["roles"]:
        text = got.get(role["url"], "")
        section = requirements_section(text)
        if section:
            role["requirements_text"] = section
            role["requirements_source"] = role["url"]
            role["requirements_read_at"] = now
        # The posting's own place and pay, when it states them, are this role's facts.
        if text and not role.get("location"):
            role["location"] = stated_location(text)
        if text and not role.get("pay"):
            match = _PAY.search(text)
            role["pay"] = match.group(0) if match else None
        # A posting date only when the posting states it; never a search engine's page date.
        if text and not role.get("posted"):
            posted = stated_posted_date(text, date.today())
            role["posted"] = posted.isoformat() if posted else None


# ---------- the run ----------


class Meter:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.searches = self.pages = self.calls = 0

    def take(self, kind: str) -> None:
        if self.calls >= self.limits.tool_calls:
            raise SearchStop("exhausted", "The run reached its call limit, so it stopped with what it had.")
        if kind == "search" and self.searches >= self.limits.searches:
            raise SearchStop("exhausted", "The run reached its search limit.")
        self.calls += 1
        if kind == "search":
            self.searches += 1
        else:
            self.pages += 1

    def usage(self) -> dict[str, int]:
        return {"searches": self.searches, "pages": self.pages, "calls": self.calls}


def _provider_answer(status: int, body: Any) -> Any:
    if status == 429:
        raise SearchStop("rate_limited", "Web search asked us to slow down. Try again later.")
    if status in {401, 403}:
        raise SearchStop("not_configured", "Web search refused the key. Check it in Settings → Web search.")
    if status >= 500 or status != 200 or not isinstance(body, dict):
        raise SearchStop("failed", "Web search had a problem answering.")
    return body


def _name_from(title: str, url: str) -> str | None:
    """The employer a search result's title names. Off a hiring board, the website's name is the
    fallback; on one, None, since the board isn't the employer and its link alone doesn't say who is."""
    employer = branded(title)[1]
    if employer:
        return employer
    if board_of(url):
        return None
    domain = domain_of(url)
    return domain.split(".")[0].replace("-", " ").title()


def search_web(
    root: Path,
    run: dict[str, Any],
    filters: Filters,
    limits: Limits,
    *,
    transport: Transport,
    key: str,
    reader: Reader | None = None,
    markers: list[str] | None = None,
    save: Callable[[dict[str, Any]], None] | None = None,
    queries: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Search, shortlist, read and corroborate. Returns public company and role results.

    `queries` pairs each query with why it's sent: "description" or an exploration search.
    Without it, the description's queries are sent.

    The run's `sources.web` records ok, empty, partial, rate_limited, timeout,
    unavailable, failed, exhausted or cancelled. Evidence found before a stop is kept.
    """
    meter = Meter(limits)
    markers = markers if markers is not None else private_markers(root, run.get("request_text", ""))
    headers = {"x-api-key": key, "content-type": "application/json"}
    web = run["sources"].setdefault("web", {})
    planned = (
        queries
        if queries is not None
        else [(query, "description") for query in build_queries(filters, limits)]
    )
    via_of = {query: via for query, via in planned}
    web.update({"status": "running", "queries": [query for query, _via in planned]})
    trail = run.setdefault("trail", [])
    started = time.monotonic()

    def note(action: str, target: str, status: str) -> None:
        trail.append({"at": utc_now(), "action": action, "target": target[:200], "status": status})
        run["usage"] = meter.usage()
        if save:
            save(run)

    def say(line: str) -> None:
        run.setdefault("progress", []).append({"at": utc_now(), "text": line[:240]})
        if save:
            save(run)

    candidates: dict[str, dict[str, Any]] = {}
    stop: SearchStop | None = None
    hits = 0
    left_out = 0
    from .posting_page import job_site
    from .posting_page import read as read_posting

    try:
        for query in web["queries"]:
            if finder.cancelled(run["id"]):
                raise SearchStop("cancelled", "Stopped.")
            meter.take("search")
            payload = {
                "query": query,
                "type": "auto",
                "numResults": limits.hits_per_search,
                "excludeDomains": sorted(finder.GATED_DOMAINS),
                "contents": {"text": {"maxCharacters": limits.excerpt_chars}, "extras": {"links": 30}},
            }
            try:
                check_outbound(root, payload, markers)
            except PrivacyError:
                # Left out, never repeated on screen; the other searches still go.
                left_out += 1
                note("search", "(left out: private details)", "blocked")
                say("Left out one search that would have included private details.")
                continue
            say(f"Searching the web for “{query}”")
            body = _provider_answer(*transport(SEARCH_URL, headers, payload, TIMEOUT_SECONDS))
            results = [item for item in body.get("results") or [] if isinstance(item, dict)]
            note("search", query, "ok" if results else "empty")
            for item in results:
                url = item.get("url")
                if not isinstance(url, str) or not valid_url(url) or gated(url):
                    continue
                hits += 1
                text = str(item.get("text") or "")[: limits.excerpt_chars]
                heading = str(item.get("title") or "")
                posting = read_posting(heading, url, text)
                if posting is None and job_site(url):
                    continue  # a job site's lists name roles, not who is hiring for each
                domain = board_key(url) or domain_of(url)
                if posting and posting.third_party:
                    # Each employer on somebody else's site is its own company there.
                    domain = f"{domain}/{_slug(posting.employer or posting.title)}"
                known = candidates.get(domain)
                if known and posting and url not in {page.url for page in [known["first"], *known["more"]]}:
                    # Another posting from the same employer, already read by this search.
                    if len(known["more"]) < 5:
                        known["more"].append(_text_page(url, text, []))
                        known["more"][-1].single = posting
                    continue
                if known or len(candidates) >= limits.candidates:
                    continue
                home = board_home(url) or f"{urlsplit(url).scheme}://{urlsplit(url).hostname}/"
                links = [
                    link for link in (item.get("extras") or {}).get("links") or [] if isinstance(link, str)
                ]
                first = _text_page(url, text, links)
                first.single = posting
                candidates[domain] = {
                    "via": via_of.get(query, "description"),
                    "name": (posting.employer if posting else None)
                    or (None if posting and posting.third_party else _name_from(heading, url)),
                    "home": home,
                    "first": first,
                    "more": [],
                    "snippet": str(item.get("text") or "")[:400],
                    "score": len(
                        finder.interest_hits(filters.interests, item.get("title"), item.get("text"))
                    ),
                }
    except SearchStop as exc:
        stop = exc
    # Companies the description found come first; exploration fills what's left of the budget.
    shortlist = sorted(
        candidates.values(), key=lambda c: (c["via"] != "description", -c["score"], c["home"])
    )[: limits.companies]
    companies: list[dict[str, Any]] = []
    fallbacks = 0
    page_failures = 0
    for candidate in shortlist if stop is None or stop.status not in {"cancelled"} else []:
        if finder.cancelled(run["id"]):
            stop = SearchStop("cancelled", "Stopped.")
            break
        first = candidate["first"]
        wanted = choose_links(candidate["home"], first.links, limits.pages_per_company)
        if first.single and first.single.third_party:
            # The site's own pages describe the site. Only the employer's hiring board helps.
            employer = first.single.employer
            wanted = [link for link in wanted if employer and _ats(link) and _space_of(link, employer)]
        say(f"Reading {candidate['name'] or 'a company'}'s pages")
        pages = [first, *candidate["more"]]
        try:
            if wanted:
                meter.take("page")
                payload = {
                    "urls": wanted,
                    "text": {"maxCharacters": limits.excerpt_chars},
                    "extras": {"links": 50},
                }
                check_outbound(root, payload, markers)
                status, body = transport(CONTENTS_URL, headers, payload, TIMEOUT_SECONDS)
                got = {
                    item.get("url"): item
                    for item in (_provider_answer(status, body).get("results") or [])
                    if isinstance(item, dict)
                }
                for url in wanted:
                    answer = got.get(url)
                    text = str((answer or {}).get("text") or "")
                    if answer and len(text) >= 200:
                        pages.append(
                            _text_page(
                                url,
                                text[: limits.excerpt_chars],
                                [
                                    link
                                    for link in (answer.get("extras") or {}).get("links") or []
                                    if isinstance(link, str)
                                ],
                            )
                        )
                    elif reader is not None and fallbacks < limits.fallback_companies:
                        # A thin or unreadable page gets one read through the safe fetch boundary.
                        page = reader(url)
                        page.kind = page_kind(url)
                        page.text = page.text[: limits.excerpt_chars]
                        pages.append(page)
                        fallbacks += 1
                    else:
                        pages.append(
                            Page(
                                url,
                                "failed",
                                reason="The page couldn't be read.",
                                read_at=utc_now(),
                                kind=page_kind(url),
                            )
                        )
                note("read", candidate["home"], "ok")
        except SearchStop as exc:
            page_failures += 1
            note("read", candidate["home"], exc.status)
            pages.append(Page(candidate["home"], "failed", reason=str(exc), read_at=utc_now()))
            if exc.status in {"rate_limited", "exhausted", "not_configured"}:
                stop = exc
        facts = company_facts(candidate["name"], candidate["home"], pages, filters)
        facts["via"] = candidate["via"]
        if stop is None and facts["roles"]:
            _read_postings(
                root, facts, meter=meter, transport=transport, headers=headers, markers=markers, limits=limits
            )
        companies.append(facts)
        if stop is not None:
            break
    run["usage"] = meter.usage()
    web["checked_at"] = utc_now()
    web["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    web["hits"] = hits
    web["companies_read"] = len(companies)
    if stop is not None:
        web["status"] = (
            stop.status if not companies else ("cancelled" if stop.status == "cancelled" else "partial")
        )
        web["detail"] = str(stop)
    elif page_failures:
        web["status"] = "partial"
        kept = "their last known facts are kept."
        web["detail"] = f"{page_failures} of {len(companies)} company sites couldn't be read; {kept}"
    elif left_out and left_out == len(web["queries"]):
        web["status"] = "blocked"
        web["detail"] = "Every search would have included private details, so nothing was sent."
    else:
        web["status"] = "ok" if hits else "empty"
    _remember_public(root, companies)
    results = []
    for company in companies:
        result = finder.company_result(company, origin="web")
        result["via"] = company.get("via", "description")
        if company["name"] or company["website"]:  # a role elsewhere can leave its employer unnamed
            results.append(result)
        results += web_roles(company)
    return results


def _remember_public(root: Path, companies: list[dict[str, Any]]) -> None:
    """Keep the newest successful facts; a failed read keeps the last good ones, marked stale."""

    def update(facts: dict[str, Any]) -> None:
        saved = facts.setdefault("companies", {})
        for company in companies:
            if company["website"] is None:
                continue  # known only from somebody else's site; the role itself stays in the run
            previous = saved.get(company["id"])
            if company["opening"] == "unknown" and previous and previous.get("opening") != "unknown":
                previous["stale_since"] = company["observed_at"]
                company.update(
                    {
                        key: previous.get(key)
                        for key in (
                            "opening",
                            "roles",
                            "possible_roles",
                            "closed_roles",
                            "work",
                            "size",
                            "contact",
                        )
                    }
                )
                # The previous status is kept, never upgraded, and says it is from an earlier read.
                company["opening_reason"] = "stale"
                company["stale_since"] = company["observed_at"]
                company["last_success"] = previous.get("last_success") or previous.get("observed_at")
            else:
                company["last_success"] = company["observed_at"]
            # Why a run searched for it belongs to that run, not to the public facts.
            saved[company["id"]] = {key: value for key, value in company.items() if key != "via"}

    finder.save_public_facts(root, update)


def web_roles(company: dict[str, Any]) -> list[dict[str, Any]]:
    """Roles an official page lists, with the repository's identity rules for their IDs."""
    from .identity import identity_key
    from .posting_page import term_of
    from .single import link_identity

    roles = []
    listed = company.get("roles") or []
    for role in listed:
        url = role["url"]
        # A page for one role is identified by its link. A list page names several roles at one link,
        # so each title there gets the exact composite identity, never a fuzzy match.
        elsewhere = role.get("evidence") == "third-party"
        alone = sum(1 for other in listed if other["url"] == url) == 1 and (
            elsewhere or page_kind(url) == "careers"
        )
        requisition = role.get("requisition")
        employer = role.get("employer") or company["name"]
        if alone and urlsplit(url).path.rstrip("/").count("/") >= 2:
            identifier = link_identity(url)
        elif requisition:
            # Two requisitions with one title on one list page: the requisition number keeps them apart.
            identifier = identity_key(
                organization=employer or company["domain"], provider_req_id=requisition
            )[0]
        else:
            identifier = identity_key(
                organization=employer or company["domain"],
                title=role["title"],
                location_text=company["location"],
            )[0]
        # A role takes the place its own lines or posting state; the company's place is the fallback.
        own_place = role.get("location")
        candidate = {
            "opportunity_id": identifier,
            "title": role["title"],
            "season": term_of(role["title"]),
            "organization": employer,
            "official_url": url,
            "location_text": own_place or company["location"],
            "compensation_text": role.get("pay"),
            "posted_on": role.get("posted"),
            "opening": "listed" if elsewhere else "verified-opening",
            "provenance": [
                {"source_id": "web-search", "source_url": url, "last_seen": company["observed_at"]}
            ],
            "description_excerpt": (role.get("work") or company["work"])[:300],
            # Pay comes only from the role's own lines or posting, never from a company page. Requirements
            # come only from the role's own posting.
            "requirements_text": role.get("requirements_text") or "",
        }
        if company.get("stale_since"):
            candidate["stale_since"] = company["stale_since"]
        result = finder.role_result(candidate, origin="web")
        result["company_id"] = company["id"]
        # Where it's listed: a hiring board, or somebody else's site by its address.
        board = finder.domain_of(url) if elsewhere else company.get("board")
        if board:
            result["board"] = board
        result["own_location"] = own_place
        # A careers page lists every kind of role; each gets its own type from its own title.
        kind = role_type(result)
        result["engagement"] = {"intern": "internship", "co-op": "co-op", "new-grad": "new-grad"}.get(
            kind, "full-time" if kind in {"entry-level", "experienced"} else "unknown"
        )
        if company.get("via"):
            result["via"] = company["via"]
        roles.append(result)
    return roles


def merge(local: list[dict[str, Any]], web: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Combine local and web results by stable ID or official URL; distinct requisitions stay distinct."""
    from .urlnorm import normalize_url

    merged = {result["id"]: result for result in local}
    urls = {
        normalize_url(r["official_url"]): r["id"]
        for r in local
        if r.get("official_url") and r["kind"] == "role"
    }
    # A role listed on somebody else's site is the same one when its employer and title already show.
    # The employer's own listing is kept, so those go first.
    named = {_same_role(result): result["id"] for result in local if result["kind"] == "role"}

    def twin_elsewhere(result: dict[str, Any]) -> str | None:
        found = named.get(_same_role(result))
        if result.get("employer") == "Unknown organization":
            return None
        if found is None or result["kind"] != "role" or result.get("opening") != "listed":
            return None
        places = {metro_of(r["evidence"]["location"]["value"]) for r in (merged[found], result)} - {None}
        return found if len(places) < 2 else None

    duplicates = 0
    for result in sorted(web, key=lambda r: r["kind"] == "role" and r.get("opening") == "listed"):
        key = (
            normalize_url(result["official_url"])
            if result.get("official_url") and result["kind"] == "role"
            else None
        )
        twin = result["id"] if result["id"] in merged else urls.get(key) if key else None
        twin = twin or twin_elsewhere(result)
        if twin:
            existing = merged[twin]
            existing.setdefault("also_seen", []).append(result["source_url"])
            # Fresh evidence from the employer's own page can verify a listed role. Evidence kept from
            # an earlier read never upgrades a status, and a role closed by the collector stays closed.
            if (
                result.get("opening") == "verified-opening"
                and not result.get("stale_since")
                and existing.get("opening") != "closed"
            ):
                existing["opening"] = "verified-opening"
            if existing["kind"] == "company":
                existing["pages"] = result.get("pages") or existing.get("pages")
                existing["contact"] = existing.get("contact") or result.get("contact")
            duplicates += 1
            continue
        merged[result["id"]] = result
        if result["kind"] == "role":
            named.setdefault(_same_role(result), result["id"])
    return list(merged.values()), duplicates


def _same_role(result: dict[str, Any]) -> tuple[str, str]:
    """A role's employer and title without case, punctuation or a company suffix."""
    employer = re.sub(r"\b(?:inc|llc|ltd|corp|co|industries)\b", "", str(result.get("employer")).lower())
    return re.sub(r"\W+", "", employer), re.sub(r"\W+", "", str(result.get("title")).lower())


def add_company_url(root: Path, url: str, filters: Filters, reader: Reader) -> dict[str, Any]:
    """Read a company site the student entered, when web search is unavailable or misses it."""
    if not valid_url(url) or urlsplit(url).username is not None:
        raise WorkspaceStateError("Enter the company's full website address, starting with https://.")
    if gated(url):
        raise WorkspaceStateError(
            "That site needs a sign-in, so it can't be read. Enter the company's own site."
        )
    home = reader(url)
    home.kind = page_kind(url)
    pages = [home]
    if home.status == "ok":
        for link in choose_links(url, home.links, 4):
            page = reader(link)
            page.kind = page_kind(link)
            pages.append(page)
    name = _name_from(home.text.splitlines()[0] if home.text else "", url)
    company = company_facts(name, f"{urlsplit(url).scheme}://{urlsplit(url).hostname}/", pages, filters)
    company["source_url"] = url
    _remember_public(root, [company])
    return {"company": finder.company_result(company, origin="web"), "roles": web_roles(company)}


def run_search(
    root: Path,
    request: finder.SearchRequest,
    *,
    corpus: finder.Corpus | None = None,
    profile: dict[str, Any] | None = None,
    projects: list[dict[str, Any]] | None = None,
    interpretation: dict[str, Any] | None = None,
    transport: Transport | None = None,
    reader: Reader | None = None,
    run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A local search, then, in combined mode, the web search; one run ID throughout.

    Local results are always kept. A web failure leaves them and says what failed; it
    never becomes an empty answer or a closure.
    """
    from .fit import explain

    run = run or finder.run_local(
        root, request, corpus=corpus, profile=profile, projects=projects, interpretation=interpretation
    )
    if request.mode == "local":
        return run
    web = run["sources"].setdefault("web", {})
    current = settings(root)
    key = search_key(root)
    if finder.cancelled(run["id"]):
        web.update({"status": "cancelled", "detail": "Stopped before web search started."})
    elif not current["external_search"]:
        web.update(
            {"status": "off", "detail": "Web search is off. Turn it on to look beyond the collected boards."}
        )
    elif not key:
        web.update(
            {
                "status": "not_configured",
                "detail": (
                    "Web search needs an Exa key. Add one in Settings → Web search, "
                    "or enter a company's website instead."
                ),
            }
        )
    else:
        try:
            found = search_web(
                root,
                run,
                request.filters,
                request.limits,
                transport=transport or http_transport,
                key=key,
                reader=reader,
                save=lambda state: finder.write_run(root, state),
            )
        except PrivacyError as exc:
            web.update({"status": "blocked", "detail": str(exc)})
            found = []
        dismissed = finder.decisions(root)["dismissed"]
        found = [result for result in found if result["id"] not in dismissed]
        for result in found:
            result["fit"] = explain(result, request.filters, profile, projects or [])
        merged, duplicates = merge(run["results"], found)
        new = finder.remember_surfaced(root, [result for result in found])
        for result in merged:
            result["new"] = bool(new.get(result["id"]))
        run["results"] = finder.rank(merged)
        run["duplicates"] = run.get("duplicates", 0) + duplicates
        if run["results"]:
            run["explanation"] = None
        elif web["status"] == "empty":
            run["explanation"] = (
                run.get("explanation") or ""
            ) + " Web search found nothing for the same filters."
    status = web.get("status")
    run["status"] = (
        "cancelled"
        if status == "cancelled"
        else "partial"
        if status
        in {
            "partial",
            "rate_limited",
            "timeout",
            "unavailable",
            "failed",
            "exhausted",
            "blocked",
        }
        else "done"
    )
    finder.write_run(root, run)
    return run
