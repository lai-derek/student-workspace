"""One job posting's own page, as a web search returns it: what it says, and whose site it's on.

A search often lands on a single posting rather than a company's site, and often on somebody
else's: an investor's job board, a school's career center or a job search site. Such a page is one
role, whatever its browser title, heading and job-type label repeat, and it says who is hiring. The
site it's on is where the role was listed, never the employer, and never the employer's own site.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from . import web_search as web
from .find_facts import stated_location
from .finder import domain_of
from .posting_dates import listed_posted_date, stated_day
from .single import parse_link

TOP_LINES = 25  # the heading and the facts under it; similar jobs and footers come later
TOP_CHARS = 1500
# Sites that list other companies' roles and whose address doesn't say so (see `job_site`).
JOB_SITES = frozenset({"builtin.com", "feeny.ai", "simplify.jobs", "themuse.com", "welcometothejungle.com"})
_JOB_WORD = re.compile(r"interns|^intern(?!at|et|al)|internship|job|career|hiring|^hire|recruit", re.I)
_LIST_PAGE = re.compile(r"^(?:careers?|jobs?|openings|positions|internships?|opportunities|search)$", re.I)
_CUT = re.compile(r"\s*[|·•]\s*")
_CHUNK = re.compile(r"\s+[-–—]\s+|\s*[,(]")
_AT = re.compile(r"^(?P<title>.+)\s+(?:@|at)\s+(?P<employer>.+)$")
_FRAME = re.compile(r"^(?:job application for|application for|apply(?: now)? (?:for|to))\s+", re.I)
_COMPANY_LINE = re.compile(
    r"^[-*\s]*(?:(?:company|employer|organization)\s*:\**\s*|employer\s+(?=[A-Z]))(?P<name>\S.*)$",
    re.I,
)
_PAY_LINE = re.compile(r"^[-*\s]*(?:compensation|salary|pay)\s*:\**\s*(?P<pay>.*\d.*)$", re.I | re.M)
_EXPIRES = re.compile(
    r"\b(?:expires|expired|closed) on\s+([A-Za-z]{3,9}\.? \d{1,2},? \d{4}|\d{4}-\d\d-\d\d)", re.I
)
_TERM = re.compile(r"\b(spring|summer|fall|autumn|winter)\s+(20\d\d)\b", re.I)
_SEASON_YEAR_PAIR = re.compile(
    r"\b(?:spring|summer|fall|autumn|winter)\s*(?:/|and|or|&|,)\s*(?:spring|summer|fall|autumn|winter)\b",
    re.I,
)
_WORK_HEADING = re.compile(
    r"^\W*(?:about the (?:role|job|position|internship)|the role|role overview|job description|"
    r"full description|responsibilities|what you(?:'|’)?ll (?:do|be doing)|what you will do)\W*$",
    re.I | re.M,
)
# How a posting names who's hiring in its closing line: "RTX is an Equal Opportunity Employer".
_SIGNED = re.compile(
    r"(?:^|[.*\n]\s*)(?!(?:We|It|This|Our|The)\b)([A-Z][\w&]*(?: [A-Z][\w&]*){0,3}) is an? "
    r"(?i:(?:[\w/-]+ ){0,3}equal opportunity)",
)
_LEGAL = re.compile(r"\b(?:inc|llc|ltd|corp|corporation|company|co|industries|technologies)\b\.?", re.I)


@dataclass(frozen=True)
class Posting:
    title: str
    employer: str | None
    third_party: bool  # listed on a site that isn't the employer's own or its hiring board
    location: str | None
    pay: str | None
    posted: str | None
    closed: bool
    requisition: str | None
    stated: bool  # the page shows a vacancy: a way to apply, a place, a type or a date
    work: str


def term_of(title: str) -> str | None:
    """The one term a title names ("summer 2027"); None when it names none, or more than one."""
    if _SEASON_YEAR_PAIR.search(title):
        return None
    named = {f"{season.lower()} {year}".replace("autumn", "fall") for season, year in _TERM.findall(title)}
    return named.pop() if len(named) == 1 else None


def names_role(text: str) -> bool:
    """Whether any part of a title is a role: "Test Intern Summer 2027 - Avionics"."""
    return any(web.role_shaped(_TERM.sub("", chunk).strip()) for chunk in _CHUNK.split(text) if chunk.strip())


def role_at(text: str) -> tuple[str, str] | None:
    """ "Test Intern - Summer 2027 at Acme" as its whole title and its employer, else None."""
    match = _AT.match(_FRAME.sub("", text.strip()))
    if not match or not names_role(match["title"]):
        return None
    employer = _named(match["employer"])
    return (match["title"].strip(), employer) if employer else None


def _named(text: str | None) -> str | None:
    """An employer's name, without a place after it: "Acme, Los Angeles" is Acme."""
    head, comma, tail = str(text or "").partition(", ")
    if comma and web._not_an_employer(tail):
        return web._employer(head)
    return web._employer(text)


def job_site(url: str) -> bool:
    """Whether a site lists other companies' roles, from its own address ("hardwarejobs.com"). A
    company's careers subdomain ("careers.acme.com") isn't one."""
    domain = domain_of(url)
    if web.board_of(url):
        return False
    return domain in JOB_SITES or bool(_JOB_WORD.search(domain.split(".")[0]))


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def belongs_to(url: str, employer: str) -> bool:
    """Whether a site's own name is the employer's: "acmespace.com" is Acme Space's."""
    labels = (urlsplit(url).hostname or "").lower().split(".")[:-1]
    words = re.findall(r"[a-z0-9]+", _LEGAL.sub(" ", employer.lower()))
    name = "".join(words) or _compact(employer)
    initials = {"".join(word[0] for word in some) for some in (words, employer.lower().split())}
    for label in map(_compact, labels):
        if len(label) < 2 or label in {"www", "jobs", "careers", "boards"}:
            continue
        if name in label or (len(label) >= 4 and label in name) or label in initials:
            return True
        if any(len(word) >= 5 and label.startswith(word) for word in words[:1]):
            return True
    return False


def _spelled(name: str, body: str) -> str:
    """A board's one-word form of a name ("Orbitalworks") as the posting itself writes it
    ("Orbital Works"), when it does; a longer slug ("Orbitfuturecorp") as the name it starts with."""
    slug = _compact(name)
    if " " in name:
        return name
    words = re.findall(r"[A-Z][\w&]*", body)
    for size in (4, 3, 2, 1):
        for match in re.finditer(rf"\b(?=([A-Z]\w*(?: [A-Z]\w*){{{size - 1}}})\b)", body):
            if _compact(match.group(1)) == slug and match.group(1) != name:
                return match.group(1)
    starts = {word for word in words if 5 <= len(word) < len(slug) and slug.startswith(word.lower())}
    often = [word for word in starts if words.count(word) >= 2]
    if often:
        return max(often, key=len)
    signed = _SIGNED.search(body)
    return signed.group(1).strip() if signed else name


def _prose(body: str) -> str:
    """The sentences that describe the work, without headings and one-word facts ("Posted", "7d ago")."""
    lines = [line for line in body.splitlines() if line and not line.startswith("#")]
    sentences = [line for line in lines if len(line.split()) >= 7 or line[0] in "-*•" or line[-1] in ".!?"]
    return "\n".join(sentences).strip()


def _place(text: str | None) -> str | None:
    """A stated place as a person writes it: Workday's "US-CA-EL SEGUNDO-E01 ~ ..." is El Segundo, CA."""
    if not text:
        return None
    coded = re.match(r"US-([A-Z]{2})-([A-Z][A-Z .']+?)(?:-|\s*~|$)", text)
    if coded:
        return f"{coded.group(2).strip().title()}, {coded.group(1)}"
    return re.sub(r"^office (?:located )?in\s+", "", text, flags=re.I)


def posting_link(url: str) -> bool:
    """Whether a link can name one posting, rather than a site's front page or its list of jobs."""
    if parse_link(url).req_id:
        return True
    parts = [part for part in urlsplit(url).path.split("/") if part]
    return bool(parts) and not _LIST_PAGE.match(parts[-1])


def remembered_as_company(facts: dict[str, Any]) -> bool:
    """Whether saved facts describe a company. Earlier versions could save a job search site, or a
    posting's own title, as one."""
    website, name = facts.get("website") or "", str(facts.get("name") or "")
    return not job_site(website) and not names_role(name) and not web._not_an_employer(name)


def _lines(text: str) -> list[str]:
    plain = web._MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    return [line.strip().replace("**", "") for line in plain.splitlines() if line.strip()]


def _whole(cut: str, lines: list[str]) -> str | None:
    """The full wording of something a browser title cut short with "…", from the page itself."""
    start = cut.split("…")[0].strip()
    if len(start) < 3:
        return None
    for line in lines[1:]:
        plain = _CUT.split(line.lstrip("# "))[0].strip()
        if plain.lower().startswith(start.lower()) and "…" not in plain and len(plain) <= 120:
            return plain
    return None


def _headline(headline: str, lines: list[str]) -> tuple[str | None, str | None, bool]:
    """The title and employer one headline states, and whether it says so outright ("at", "@")."""
    first = _FRAME.sub("", _CUT.split(headline)[0].strip())
    match = _AT.match(first)
    if match and "…" in first:
        title: str | None = match["title"].strip()
        name: str | None = match["employer"].strip()
        title = _whole(title, lines) if title and "…" in title else title
        name = _whole(name, lines) if name and "…" in name else name
        if title and names_role(title):
            return title, _named(name), bool(name)
        return None, None, False
    outright = role_at(first)
    if outright:
        return outright[0], outright[1], True
    # A page headed "Intern - Avionics" is a role in a team; nothing in it names the employer.
    if names_role(first) and any(
        line.startswith("#") and line.lstrip("# ").lower() == first.lower() for line in lines
    ):
        rest = _CUT.split(headline)[1:]
        return first, next((name for part in rest for name in [web._employer(part)] if name), None), False
    title, name = web.branded(headline)
    return title, name, False


def read(title: str, url: str, text: str, today: date | None = None) -> Posting | None:
    """The one posting a search result's page holds, or None when it isn't a posting's page."""
    today = today or date.today()
    if not posting_link(url):
        return None
    lines = _lines(text)
    top = lines[:TOP_LINES]
    heading = next((line.lstrip("# ") for line in top if line.startswith("#")), "")
    listing_site = job_site(url)
    role: str | None = None
    employer: str | None = None
    outright = False
    for headline in dict.fromkeys(
        filter(None, [title.strip("# "), lines[0].strip("# ") if lines else "", heading])
    ):
        found, name, clear = _headline(headline, top)
        if name and listing_site and belongs_to(url, name):
            name = None  # the site's own name, not who hires
        plain = re.sub(r"^20\d\d\s+", "", found or "").replace("’", "'")
        if role is None and found and (clear or web.board_of(url) or web.role_title(plain)):
            role = found
        if name and (employer is None or (clear and not outright)):
            employer, outright = name, clear
    if role is None:
        return None
    # "Power Electronics Internship, Acme" headed the page titled "Acme Power Electronics Internship".
    head, comma, tail = heading.rpartition(", ")
    if comma and employer is None and role.lower() == f"{tail} {head}".lower():
        role, employer, outright = head, web._employer(tail), True
    for line in top:
        stated = _COMPANY_LINE.match(line)
        name = web._employer(stated["name"]) if stated else None
        if name:
            employer, outright = name, True
            break
    # A browser title ends with its site's name: "Acme — JobSite" on jobsite.dev is Acme.
    named, _dash, site = re.sub(r"\s+[|·–—-]\s+", "\n", employer or "").rpartition("\n")
    if named and _compact(site) == _compact(domain_of(url).split(".")[0]):
        employer = named.replace("\n", " - ")
    block = "\n".join(top)[:TOP_CHARS]
    third_party = web.board_of(url) is None and (
        listing_site or bool(employer and not belongs_to(url, employer))
    )
    expires = _EXPIRES.search(block)
    ended = stated_day(expires.group(1)) if expires else None
    pay = _PAY_LINE.search(block)
    amount = web._PAY.search(block)
    requisition = web._REQ.search(block)
    posted = listed_posted_date(block, today)
    body = "\n".join(lines)
    space = _compact((web.board_key(url) or "/").split("/", 1)[1])
    if space and (employer is None or _compact(employer) == space):
        # The board's own code for the employer, or nothing: use the name the posting writes.
        spelled = _spelled(employer or space, body)
        employer = spelled if employer or _compact(spelled) == space and spelled != space else None
    # "Acme · Torrance, CA" gives the place its own line.
    place = stated_location("\n".join(part.lstrip("-* ") for line in top for part in _CUT.split(line)))
    start = _WORK_HEADING.search(body)
    return Posting(
        title=role,
        employer=employer,
        third_party=third_party,
        location=_place(place),
        pay=pay["pay"].strip()[:120] if pay else amount.group(0) if amount else None,
        posted=posted.isoformat() if posted else None,
        closed=any(web._closed(line) for line in top[:12]) or bool(ended and ended < today),
        requisition=requisition.group(1) if requisition else None,
        stated=bool(web._DETAILS.search(block) or posted),
        work=_prose(body[start.end() :] if start else body)[:600],
    )
