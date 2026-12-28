"""Ask the employer's site about the roles Find is about to read: posted when, and still open?

Search results rarely say either, and both decide whether a role is worth an application. A search
engine's copy of a posting can be weeks older than the posting, so a role found on the web is looked
up on its own site: the job site's public endpoint, or the page itself. Everything goes through
`Fetcher`, all within a few seconds. A role that isn't answered in time, or whose site doesn't let
the app read it, keeps what it had.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .http_client import Fetcher, FetchOutcome
from .posting_dates import age_days
from .single import JobAnswer, PostingLink, job_answer, parse_link

SECONDS = 15.0
WORKERS = 12
# Each site's own field for the day the posting went up.
_POSTED = {"greenhouse": "first_published", "ashby": "publishedAt", "smartrecruiters": "releasedDate"}
Ask = Callable[[PostingLink, str, str], JobAnswer]
_ROLE = r"(?:job|role|position|posting|opening|vacancy|requisition|listing|opportunity)"
# A whole page is searched for these, so each names the role or its applications.
_CLOSED = re.compile(
    rf"\bno longer accepting (?:new )?applications\b|\bnot accepting (?:new )?applications\b|"
    rf"\bapplications? (?:are|is|have|has)(?: now| been)? closed\b|"
    rf"\b{_ROLE}(?: posting| opening| listing)? (?:is|has|was)(?: now| already| been)* "
    rf"(?:closed|filled|expired)\b|"
    rf"\b{_ROLE}(?: posting| opening| listing)?(?: you\W{{1,3}}re looking for)? "
    rf"(?:is|may be)? ?no longer (?:available|open|active)\b",
    re.I,
)
# "If this role is no longer available, …" and "once the position has been filled" are not news.
_IF = re.compile(r"\b(?:if|when|once|until|unless|after|before|may|might)\b", re.I)
_SIGN_IN = re.compile(r"log-?in|sign-?in|sso|auth", re.I)


def page_answer(out: FetchOutcome, url: str, title: str) -> JobAnswer:
    """Whether a posting's own page says it is gone. Anything unclear is no answer."""
    from .web_search import page_from_html

    if out.status in (404, 410):
        return JobAnswer(None, "the page doesn't exist any more", gone=True)
    if not out.ok or not out.text:
        return JobAnswer(None, "the page could not be read")
    lines = page_from_html(url, out.text).text.splitlines()
    if any(len(line) < 200 and _CLOSED.search(line) and not _IF.search(line) for line in lines):
        return JobAnswer(None, "the page says it is closed", gone=True)
    # A site that sends a finished posting's link to its list of jobs: the link's own ID is gone
    # from the address, and the page doesn't name the role.
    final = out.final_url or url
    name = unquote(urlsplit(url).path).rstrip("/").rsplit("/", 1)[-1].lower()
    here, there = ((urlsplit(link).hostname or "").removeprefix("www.") for link in (url, final))
    if (
        here == there
        and name
        and name not in unquote(final).lower()
        and not _SIGN_IN.search(final)
        and title.lower() not in " ".join(lines).lower()
        and len(lines) > 5
    ):
        return JobAnswer(None, "the link leads to another page", gone=True)
    if title and title.lower() in " ".join(lines).lower():
        return JobAnswer({})
    return JobAnswer(None, "the page doesn't show the role")


def _asker(root: Path) -> Ask:
    from .config import load_workspace_config

    cfg, errors = load_workspace_config(root)
    if errors:
        raise ValueError("; ".join(errors))
    cfg.fetch.max_retries = 0
    cfg.fetch.timeout_seconds = min(cfg.fetch.timeout_seconds, 8)
    cfg.fetch.per_domain_min_interval_seconds = min(cfg.fetch.per_domain_min_interval_seconds, 0.2)
    fetcher = Fetcher(cfg)

    def ask(link: PostingLink, url: str, title: str) -> JobAnswer:
        if link.provider and link.org:
            return job_answer(fetcher, link, url)
        return page_answer(fetcher.fetch(url, use_cache_fallback=False), url, title)

    return ask


def check(
    root: Path, roles: list[dict[str, Any]], *, ask: Ask | None = None, seconds: float = SECONDS
) -> int:
    """Fill in posting dates and mark which listings are live or gone. Returns how many were answered."""
    from .adding import SOURCE_ID
    from .web_search import gated

    links = [str(role.get("official_url") or "") for role in roles]
    asked = []
    for role, url in zip(roles, links, strict=True):
        link = parse_link(url)
        dated = link.provider in _POSTED and link.org and link.req_id and not role.get("posted_date")
        # A check for new roles reads a collected role's own site. One found on the web or added by
        # link is looked up here, unless its link is a list of several roles.
        alone = role.get("origin") == "web" or role.get("source") in {"web-search", SOURCE_ID}
        found = alone and url and links.count(url) == 1 and not gated(url)
        if dated or found:
            asked.append((role, link, url))
    if not asked:
        return 0
    ask = ask or _asker(root)
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    jobs = {
        pool.submit(ask, link, url, str(role.get("title") or "")): (role, link) for role, link, url in asked
    }
    deadline = time.monotonic() + seconds
    done, _late = wait(jobs, timeout=max(0.0, deadline - time.monotonic()))
    pool.shutdown(wait=False, cancel_futures=True)
    answered = 0
    for job in done:
        role, link = jobs[job]
        if job.exception() is not None:
            continue
        answer = job.result()
        facts = role.setdefault("facts", {})
        if answer.gone:
            role["opening"] = facts["opening"] = "closed"
        elif answer.job is not None:
            facts["live"] = True
            posted = str(answer.job.get(_POSTED.get(str(link.provider), "")) or "")[:10]
            age = age_days(posted, date.today())
            if not role.get("posted_date") and age is not None and posted <= date.today().isoformat():
                role["posted_date"] = facts["posted"] = posted
                facts["age_days"] = age
        else:
            continue
        answered += 1
    return answered
