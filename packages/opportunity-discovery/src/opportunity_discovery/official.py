"""Read only the official web destination already recorded in the collection.

A check starts from a collected lead, never from a URL a model chose. When the recorded link
names a supported job site, the posting is read through that site's public endpoint, the one the
collector reads; otherwise the recorded page is read. Whether the text shows this posting, and
whether it is still open, is for the tool-less reader to judge.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import Any
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from publicsuffixlist import PublicSuffixList
from student_workspace.agent.posting import split_html
from student_workspace.state import WorkspaceStateError, valid_url

from .http_client import NOT_WEB_REDIRECT, Fetcher
from .models import SourceSpec
from .single import PostingLink, job_answer, login_only, not_read, parse_link, posting_html

_SIGN_IN = re.compile(r"^(?:log[ -]?in|sign[ -]?in|authentication required)\b", re.I)
_GATE_PATH = re.compile(r"(?:^|/)(?:login|signin|sign-in|log-in|oauth2?|captcha|challenge)(?:/|$)", re.I)
_BOARD = re.compile(r"[A-Za-z0-9][\w.-]*")

_OTHER_SITE = "redirects to another site: "
_NOT_WEB = NOT_WEB_REDIRECT
UNCONFIRMED = "Collected with the lead; not confirmed on the official page."


class MaybeClosed(WorkspaceStateError):
    """The job site or page suggests the posting was taken down. Never a closure by itself."""


@dataclass(frozen=True)
class Reading:
    visible: str
    hidden: str
    url: str  # the page or job-site endpoint that was read
    source: str  # "official page" or "job site"


def recorded_link(candidate: dict[str, Any]) -> str:
    for key in ("application_url", "canonical_url"):
        value = candidate.get(key)
        if isinstance(value, str) and valid_url(value):
            return value
    raise WorkspaceStateError("Collection has no official link for that opportunity.")


def link_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _gate(url: str) -> str | None:
    if login_only(url) or _GATE_PATH.search(unquote(urlsplit(url).path)):
        return "The destination requires sign-in or verification."
    if not_read(url):
        return "The destination is only opened by the student, never read automatically."
    return None


@cache
def _suffixes() -> PublicSuffixList:
    return PublicSuffixList()  # the snapshot bundled with the package; nothing is downloaded


def site(host: str) -> str:
    """The registrable domain (eTLD+1) by the Public Suffix List, or the host if it has none."""
    host = host.rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return _suffixes().privatesuffix(host) or host
    return host


def _same_site(recorded: str) -> Callable[[str], str | None]:
    """A redirect guard: stay on the recorded link's site, and never reach a sign-in or check page.

    The official page is the one the collection recorded, so facts from an unrelated site (an
    aggregator, a parked domain) are never reported as official. One site can still host many
    employers, as Workday's myworkdayjobs.com does; Workday postings are read by ID instead.
    """

    def guard(url: str) -> str | None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return _NOT_WEB
        destination = site(parts.hostname)
        return _OTHER_SITE + destination if destination != recorded else _gate(url)

    return guard


def _blocked_page(soup: BeautifulSoup) -> bool:
    if soup.select_one('input[type="password"], .g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form'):
        return True
    return any(
        _SIGN_IN.search(label.get_text(" ", strip=True))
        or re.match(
            r"^(?:verify (?:that )?you are human|just a moment|access denied)\b",
            label.get_text(" ", strip=True),
            re.I,
        )
        for label in soup.select("title, h1")
    )


def fetch_page(fetcher: Fetcher, url: str) -> tuple[str, str, str]:
    """Return visible HTML text, separated hidden text and the observed URL."""
    host = urlsplit(url).hostname
    if not host or _gate(url):
        raise WorkspaceStateError("The destination requires sign-in or verification.")
    response = fetcher.fetch(url, use_cache_fallback=False, redirect_guard=_same_site(site(host)))
    if response.state == "robots-blocked":
        raise WorkspaceStateError("The site disallows this check in robots.txt.")
    if response.status in {401, 403}:
        raise WorkspaceStateError("The site requires sign-in or blocked the check.")
    if response.status in {404, 410}:
        raise MaybeClosed("The official page no longer exists, so the posting may be closed.")
    if not response.ok or not response.text:
        if response.error and response.error.startswith((_OTHER_SITE, _NOT_WEB)):
            raise WorkspaceStateError(f"The page {response.error}.")
        if response.error and "requires sign-in" in response.error:
            raise WorkspaceStateError("The site requires sign-in or verification.")
        raise WorkspaceStateError("The site did not return a readable page.")
    final = response.final_url or url
    if _gate(final) or _blocked_page(BeautifulSoup(response.text, "html.parser")):
        raise WorkspaceStateError("The site requires sign-in or verification.")
    if (
        response.content_type
        and "html" not in response.content_type
        and not response.content_type.startswith("text/plain")
    ):
        raise WorkspaceStateError("The site did not return a readable posting page.")
    visible, hidden = split_html(response.text)
    if not visible.strip():
        raise WorkspaceStateError("The posting page contained no visible text.")
    return visible, hidden, final


def job_site_link(
    candidate: dict[str, Any], url: str, sources: Mapping[str, SourceSpec]
) -> PostingLink | None:
    """The supported job site and posting a lead's record names, or None.

    A job-site link names its board. A company page that embeds a job site names only the
    posting, so the board comes from the source that collected this lead, never from the page.
    """
    link = parse_link(url)
    if not link.provider or not link.req_id:
        return None
    if link.org:
        return link if _BOARD.fullmatch(link.org) else None
    if str(candidate.get("provider_req_id") or "").lower() != link.req_id.lower():
        return None
    for item in candidate.get("provenance") or []:
        spec = sources.get(str(item.get("source_id"))) if isinstance(item, dict) else None
        if spec is None or spec.adapter != link.provider:
            continue
        board = spec.endpoint_config.get("board") or spec.endpoint_config.get("org")
        if isinstance(board, str) and _BOARD.fullmatch(board):
            return replace(link, org=board)
    return None


def check_lead(fetcher: Fetcher, candidate: dict[str, Any], sources: Mapping[str, SourceSpec]) -> Reading:
    """Read a collected lead's posting: its job site's endpoint first, then the recorded page."""
    url = recorded_link(candidate)
    link = job_site_link(candidate, url, sources)
    site_reason, gone = "", False
    if link is not None and link.provider:
        answer = job_answer(fetcher, link, url)
        if answer.job is not None:
            visible, hidden = split_html(posting_html(link.provider, answer.job))
            if visible.strip():
                return Reading(visible, hidden, url, "job site")
            site_reason = "the job site's answer had no posting text"
        else:
            site_reason, gone = answer.reason, answer.gone
    try:
        visible, hidden, final = fetch_page(fetcher, url)
    except WorkspaceStateError as exc:
        if not site_reason:
            raise
        message = f"{exc} The job site's own listing couldn't be read either: {site_reason}."
        if isinstance(exc, MaybeClosed):
            raise MaybeClosed(message) from exc
        if gone:
            raise MaybeClosed(f"{message} The posting may be closed.") from exc
        raise WorkspaceStateError(message) from exc
    return Reading(visible, hidden, final, "official page")


def unconfirmed(candidate: dict[str, Any]) -> dict[str, str]:
    """What the collection holds for a lead whose official page couldn't be checked."""
    excerpt = candidate.get("description_excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        return {}
    return {"collected_excerpt": excerpt.strip()[:1200], "collected_excerpt_note": UNCONFIRMED}
