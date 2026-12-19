"""Fetch one posting from its link, for a posting the student adds.

Supported job sites answer through the same public endpoints and the same record
builders the collector uses, so the posting gets the ID it would have if it were
collected. Other public pages are read as they are. Every request goes through
`Fetcher`, so robots.txt, rate limits and the public-address checks apply.
Nothing here signs in, and sites known to need a login are not contacted.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from .adapters.ashby import AshbyAdapter
from .adapters.base import DEFAULT_EXCERPT_CHARS, bounded_excerpt
from .adapters.greenhouse import GreenhouseAdapter
from .adapters.lever import LeverAdapter
from .adapters.programpage import _select_jsonld
from .adapters.smartrecruiters import SmartRecruitersAdapter
from .extraction import description_location, extract_description, extract_work_excerpt
from .http_client import Fetcher, FetchOutcome
from .identity import identity_key
from .models import RawOpportunity

# These show a posting only to people who are signed in, so they are not fetched.
LOGIN_ONLY = ("linkedin.com", "joinhandshake.com", "glassdoor.com")
# These are opened only by the student. Their terms don't allow automated reading, so nothing here,
# web search or a fallback read included, ever fetches them. The student adds what they find there.
NOT_READ = ("wellfound.com", "angel.co", "workatastartup.com", "ycombinator.com")
NOT_READ_REASON = (
    "this site is only opened by you, so its postings are not read; add the role's details yourself"
)
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


@dataclass(frozen=True)
class PostingLink:
    """What a link says about the posting before anything is fetched."""

    provider: str | None = None
    org: str | None = None
    req_id: str | None = None
    site: str | None = None  # Workday's site and path, or Lever's region


@dataclass(frozen=True)
class FetchedPosting:
    raw: RawOpportunity | None
    reason: str  # why there is no posting, for the student; empty when there is one
    login: bool = False
    visible: str | None = None
    hidden: str = ""
    final_url: str | None = None
    employer_domain: str = ""


def parse_link(url: str) -> PostingLink:
    """The job site and requisition a link names, matching what the collector records."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return PostingLink()
    host = (parts.hostname or "").lower()
    path = parts.path
    query = {key.lower(): values[-1] for key, values in parse_qs(parts.query).items()}
    if host.endswith("greenhouse.io"):
        match = re.match(r"/(?P<org>[^/]+)/jobs/(?P<id>\d+)", path)
        if match:
            return PostingLink("greenhouse", match["org"], match["id"])
        if query.get("for") and (query.get("token") or "").isdigit():
            return PostingLink("greenhouse", query["for"], query["token"])
    if host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        match = re.match(rf"/(?P<org>[\w-]+)/(?P<id>{_UUID})", path, re.I)
        if match:
            region = "eu" if host == "jobs.eu.lever.co" else None
            return PostingLink("lever", match["org"], match["id"].lower(), region)
    if host == "jobs.ashbyhq.com":
        match = re.match(rf"/(?P<org>[^/]+)/(?P<id>{_UUID})", path, re.I)
        if match:
            return PostingLink("ashby", match["org"], match["id"].lower())
    if host in {"careers.smartrecruiters.com", "jobs.smartrecruiters.com"}:
        match = re.match(r"/(?P<org>[\w-]+)/(?P<id>\d+)", path)
        if match:
            return PostingLink("smartrecruiters", match["org"], match["id"])
    match = re.fullmatch(r"(?:www\.)?(?P<tenant>[^.]+)\.wd\d+\.myworkday(?:jobs|sites)\.com", host)
    if match:
        place = re.match(
            r"(?:/[a-z]{2}-[A-Z]{2})?/(?P<site>[^/]+)/(?:job/)?job/(?P<rest>.+)", path
        ) or re.match(r"(?:/[a-z]{2}-[A-Z]{2})?/(?P<site>[^/]+)/job/(?P<rest>.+)", path)
        if place:
            rest = place["rest"].rstrip("/").removesuffix("/apply")
            return PostingLink(
                "workday", match["tenant"], rest.rsplit("_", 1)[-1], f"{place['site']}/job/{rest}"
            )
    # A company's own careers page that embeds a job site names the requisition in the link.
    if (query.get("gh_jid") or "").isdigit():
        return PostingLink("greenhouse", None, query["gh_jid"])
    if re.fullmatch(_UUID, query.get("ashby_jid", ""), re.I):
        return PostingLink("ashby", None, query["ashby_jid"].lower())
    return PostingLink()


def link_identity(url: str) -> str:
    """The ID the collector would give this posting, from the link alone."""
    link = parse_link(url)
    return identity_key(provider=link.provider, provider_req_id=link.req_id, canonical_url=url)[0]


def login_only(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in LOGIN_ONLY)


def not_read(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in NOT_READ)


@dataclass(frozen=True)
class JobAnswer:
    """A job site's own answer for one posting, or why there isn't one."""

    job: dict[str, Any] | None
    reason: str = ""
    gone: bool = False  # the job site says the posting doesn't exist any more


def _fetched_json(fetcher: Fetcher, url: str) -> tuple[Any, JobAnswer]:
    # Job-site endpoints never need to leave their own host.
    out = fetcher.fetch(url, use_cache_fallback=False, allowed_hosts={urlsplit(url).hostname or ""})
    if not out.ok or not out.text:
        return None, JobAnswer(None, _failure(out), gone=out.status in (404, 410))
    try:
        return json.loads(out.text), JobAnswer(None)
    except ValueError:
        return None, JobAnswer(None, "the job site's answer could not be read")


def _failure(out: FetchOutcome) -> str:
    if out.state == "robots-blocked":
        return "the site asks not to be read by programs (robots.txt)"
    if out.status in (401, 403):
        return "the site did not show the page without signing in"
    if out.status in (404, 410):
        return "the page doesn't exist any more"
    return f"the page could not be read ({out.error or out.status})"


def job_answer(fetcher: Fetcher, link: PostingLink, url: str = "") -> JobAnswer:
    """One posting from the public endpoint the collector reads for its job site.

    `url` is the posting's own link, needed only for Workday, whose endpoint is on that host.
    """
    org, req = link.org or "", link.req_id or ""
    if link.provider == "greenhouse":
        job, failed = _fetched_json(fetcher, f"https://boards-api.greenhouse.io/v1/boards/{org}/jobs/{req}")
        if isinstance(job, dict) and str(job.get("id")) == req:
            return JobAnswer(job)
    elif link.provider == "lever":
        host = "api.eu.lever.co" if link.site == "eu" else "api.lever.co"
        job, failed = _fetched_json(fetcher, f"https://{host}/v0/postings/{org}/{req}?mode=json")
        if isinstance(job, dict) and job.get("id") == req and isinstance(job.get("hostedUrl"), str):
            return JobAnswer(job)
    elif link.provider == "ashby":
        # Ashby has no public endpoint for one posting; this is the board the collector reads.
        board, failed = _fetched_json(fetcher, f"https://api.ashbyhq.com/posting-api/job-board/{org}")
        jobs = board.get("jobs") if isinstance(board, dict) else None
        for job in jobs if isinstance(jobs, list) else []:
            if isinstance(job, dict) and str(job.get("id")).lower() == req:
                return JobAnswer(job)
        if isinstance(jobs, list):
            failed = JobAnswer(None, "the job board doesn't list this posting any more", gone=True)
    elif link.provider == "smartrecruiters":
        job, failed = _fetched_json(
            fetcher, f"https://api.smartrecruiters.com/v1/companies/{org}/postings/{req}"
        )
        if isinstance(job, dict) and str(job.get("id")) == req:
            return JobAnswer(job)
    elif link.provider == "workday":
        host = urlsplit(url).hostname or ""
        site, _, rest = (link.site or "").partition("/job/")
        page, failed = _fetched_json(fetcher, f"https://{host}/wday/cxs/{org}/{site}/job/{rest}")
        job = page.get("jobPostingInfo") if isinstance(page, dict) else None
        if isinstance(job, dict) and job.get("title"):
            return JobAnswer(job)
    else:
        return JobAnswer(None, "the job site is not supported")
    return JobAnswer(None, failed.reason or "the job site's answer did not contain this posting", failed.gone)


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _dicts(value: Any) -> list[dict[str, Any]]:
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [item for item in items if isinstance(item, dict)]


def posting_html(provider: str, job: dict[str, Any]) -> str:
    """A job site's answer as HTML, to be read like the posting page.

    Job-site JSON is untrusted, so a field of an unexpected type is skipped, never an error.
    """
    title: Any
    place: Any
    if provider == "greenhouse":
        title, place = job.get("title"), _obj(job.get("location")).get("name")
        body = html.unescape(str(job.get("content") or ""))  # Greenhouse escapes its HTML once
    elif provider == "lever":
        title, place = job.get("text"), _obj(job.get("categories")).get("location")
        lists = "".join(
            f"<h3>{html.escape(str(item.get('text') or ''))}</h3><ul>{item.get('content') or ''}</ul>"
            for item in _dicts(job.get("lists"))
        )
        body = "\n".join((str(job.get("description") or ""), lists, str(job.get("additional") or "")))
    elif provider == "ashby":
        title, place = job.get("title"), job.get("location")
        body = str(job.get("descriptionHtml") or "") or html.escape(str(job.get("descriptionPlain") or ""))
    elif provider == "smartrecruiters":
        title, place = job.get("name"), _obj(job.get("location")).get("fullLocation")
        body = "".join(
            f"<h3>{html.escape(str(item.get('title') or ''))}</h3>{item.get('text') or ''}"
            for item in _dicts(_obj(job.get("jobAd")).get("sections"))
        )
    elif provider == "workday":
        title, place = job.get("title"), job.get("location")
        body = str(job.get("jobDescription") or "")
    else:
        return ""
    head = "".join(
        f"<{tag}>{html.escape(value)}</{tag}>"
        for tag, value in (("h1", title), ("p", place))
        if isinstance(value, str) and value.strip()
    )
    return f"{head}\n{body}"


def _supported(fetcher: Fetcher, link: PostingLink) -> tuple[RawOpportunity | None, str]:
    answer = job_answer(fetcher, link)
    if answer.job is None:
        return None, answer.reason
    org, limit = link.org or "", DEFAULT_EXCERPT_CHARS
    if link.provider == "greenhouse":
        return GreenhouseAdapter()._record(answer.job, org, limit), ""
    if link.provider == "lever":
        return LeverAdapter()._record(answer.job, org, limit), ""
    if link.provider == "ashby":
        return AshbyAdapter()._record(answer.job, org, limit), ""
    return SmartRecruitersAdapter()._record(answer.job, org, limit), ""


def _workday(fetcher: Fetcher, url: str, link: PostingLink) -> tuple[RawOpportunity | None, str]:
    answer = job_answer(fetcher, link, url)
    job = answer.job
    if job is None:
        return None, answer.reason
    content = str(job.get("jobDescription") or "")
    facts = extract_description(content)
    title, location = str(job["title"]), str(job.get("location") or "") or description_location(content)
    work = extract_work_excerpt(content, limit=DEFAULT_EXCERPT_CHARS)
    return (
        RawOpportunity(
            title=title.strip(),
            canonical_url=url,
            organization=(link.org or "").replace("-", " ").title(),
            provider="workday",
            provider_req_id=str(job.get("jobReqId") or link.req_id),
            location_text=location or None,
            remote_signal="remote" if "remote" in str(location or "").lower() else None,
            posted_date=str(job.get("startDate") or "")[:10] or None,
            employment_type="internship" if re.search(r"\bintern(?:ship)?\b", title, re.I) else None,
            description_excerpt=work or bounded_excerpt(facts["requirements_text"] or content),
            **facts,
        ),
        "",
    )


def _text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name")
    return value.strip() or None if isinstance(value, str) else None


def _address(value: Any) -> str | None:
    place = value[0] if isinstance(value, list) and value else value
    address = place.get("address") if isinstance(place, dict) else None
    if isinstance(address, str):
        return address.strip() or None
    if not isinstance(address, dict):
        return None
    parts = (
        address.get("addressLocality"),
        address.get("addressRegion"),
        _text(address.get("addressCountry")),
    )
    return ", ".join(str(part) for part in parts if isinstance(part, str) and part) or None


SCRIPT_ONLY = "the page shows its posting only through script; paste its text or use an image"


def script_only(html: str) -> bool:
    """A page whose posting loads by script: it runs scripts, has no posting data and almost no text."""
    soup = BeautifulSoup(html, "html.parser")
    if not any(tag.get("type", "").lower() != "application/ld+json" for tag in soup.find_all("script")):
        return False
    if _text((_select_jsonld(soup, "JobPosting") or {}).get("description")):
        return False
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "title"]):
        tag.decompose()
    main = soup.select_one("main, article") or soup.body or soup
    return len(main.get_text(" ", strip=True)) < 200


def read_page(html: str, url: str, link: PostingLink) -> RawOpportunity | None:
    """What a public page says about itself. Fields it doesn't state stay unknown."""
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one('input[type="password"]') is not None:
        return None
    data = _select_jsonld(soup, "JobPosting") or {}
    heading = soup.select_one("h1")
    meta = soup.select_one('meta[property="og:title"]')
    title = (
        _text(data.get("title"))
        or (heading.get_text(" ", strip=True) if heading else None)
        or _text(meta.get("content") if meta else None)
        or (soup.title.get_text(" ", strip=True) if soup.title else None)
    )
    if not title:
        return None
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript"]):
        tag.decompose()
    main = soup.select_one("main, article") or soup.body or soup
    content = _text(data.get("description")) or main.get_text("\n", strip=True)
    facts = extract_description(content)
    deadline = re.match(r"\d{4}-\d{2}-\d{2}", str(data.get("validThrough") or ""))
    work = extract_work_excerpt(content, limit=DEFAULT_EXCERPT_CHARS)
    raw = RawOpportunity(
        title=title[:300],
        canonical_url=url,
        organization=_text(data.get("hiringOrganization")),
        provider=link.provider,
        provider_req_id=link.req_id,
        location_text=_address(data.get("jobLocation")) or description_location(content),
        posted_date=str(data.get("datePosted") or "")[:10] or None,
        employment_type="internship" if re.search(r"\bintern(?:ship)?\b", title, re.I) else None,
        description_excerpt=work or bounded_excerpt(content),
        **facts,
    )
    if deadline:
        raw.deadline = deadline[0]
    return raw


def _ai_page(fetcher: Fetcher, url: str, link: PostingLink) -> FetchedPosting | None:
    from student_workspace.agent.posting import split_html

    out = fetcher.fetch(url, use_cache_fallback=False)
    if not out.ok or not out.text or "html" not in (out.content_type or "html"):
        return None
    final = out.final_url or url
    if login_only(final):
        return FetchedPosting(None, "this site needs a sign-in", login=True)
    if not_read(final):
        return FetchedPosting(None, NOT_READ_REASON)
    if script_only(out.text):
        return None  # a job site's own listing may still answer; otherwise the student pastes it
    raw = read_page(out.text, final, link)
    if raw is None:
        return None
    soup = BeautifulSoup(out.text, "html.parser")
    data = _select_jsonld(soup, "JobPosting") or {}
    employer = data.get("hiringOrganization")
    employer_url = employer.get("sameAs") if isinstance(employer, dict) else None
    try:
        employer_host = (urlsplit(employer_url).hostname or "") if isinstance(employer_url, str) else ""
    except ValueError:
        employer_host = ""
    visible, hidden = split_html(str(soup))
    description, hidden_description = split_html(str(data.get("description") or ""))
    facts = [raw.title, raw.organization, raw.location_text, raw.deadline, description, visible]
    return FetchedPosting(
        raw,
        "",
        visible="\n\n".join(str(value) for value in facts if value),
        hidden=hidden + hidden_description,
        final_url=final,
        employer_domain=employer_host,
    )


def fetch_posting(fetcher: Fetcher, url: str, *, for_ai: bool = False) -> FetchedPosting:
    """One posting from its link, or the reason there isn't one."""
    if login_only(url):
        return FetchedPosting(None, "this site needs a sign-in, so its postings are not read", login=True)
    if not_read(url):
        return FetchedPosting(None, NOT_READ_REASON)
    link = parse_link(url)
    if for_ai:
        page = _ai_page(fetcher, url, link)
        if page is not None:
            return page
    reason = ""
    if link.provider == "workday":
        raw, reason = _workday(fetcher, url, link)
        if raw is not None:
            return FetchedPosting(raw, "")
    elif link.provider and link.org:
        raw, reason = _supported(fetcher, link)
        if raw is not None:
            return FetchedPosting(raw, "")
    if for_ai:
        return FetchedPosting(
            None, reason or "the public posting could not be read; paste its text or use an image"
        )
    out = fetcher.fetch(url, use_cache_fallback=False)
    if not out.ok or not out.text:
        return FetchedPosting(None, reason or _failure(out), login=out.status in (401, 403))
    if "html" not in (out.content_type or "html"):
        return FetchedPosting(None, "the link is a file, not a page")
    if script_only(out.text):
        return FetchedPosting(None, SCRIPT_ONLY)
    raw = read_page(out.text, url, link)
    if raw is None:
        return FetchedPosting(None, "the page asks for a sign-in or has no posting to read", login=True)
    return FetchedPosting(raw, "")
