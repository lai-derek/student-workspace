"""Read only the official web destination already recorded in the collection."""

from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from student_workspace.agent.posting import split_html
from student_workspace.state import WorkspaceStateError, valid_url

from .http_client import Fetcher
from .single import login_only

_SIGN_IN = re.compile(r"^(?:log[ -]?in|sign[ -]?in|authentication required)\b", re.I)
_GATE_PATH = re.compile(r"(?:^|/)(?:login|signin|sign-in|log-in|oauth2?|captcha|challenge)(?:/|$)", re.I)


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
    return None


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
    response = fetcher.fetch(url, allowed_hosts={host}, use_cache_fallback=False, redirect_guard=_gate)
    if response.state == "robots-blocked":
        raise WorkspaceStateError("The site disallows this check in robots.txt.")
    if response.status in {401, 403}:
        raise WorkspaceStateError("The site requires sign-in or blocked the check.")
    if not response.ok or not response.text:
        if response.error and "outside the configured host set" in response.error:
            raise WorkspaceStateError("The page redirects to another domain.")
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
