"""Ashby's application page saves each answer as it is given, and its Submit sends none of them.

So a form filled with those saves stopped would arrive empty. The package says the site works this
way before the student confirms it; after that, the application browser lets through the page's own
saves of confirmed answers and files, and of what the student then enters by hand.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import APIResponse, Request

HOST = "jobs.ashbyhq.com"
API = "/api/non-user-graphql"
NOTICE = (
    "This site saves each answer as it is filled in: once you confirm and open the form, your answers and "
    "files are saved with the employer's job site before you click Submit. Nothing is submitted until you do."
)


def hosts(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == HOST


def _texts(value: Any, key: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _texts(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item, key)
    elif value is not None and not isinstance(value, bool) and key != "providerLocationId":
        yield str(value)


class Saves:
    """Which of the page's saves may leave: `approved` texts, `files` as (name, SHA-256)."""

    def __init__(
        self,
        approved: Callable[[str], bool],
        files: set[tuple[str, str]],
        sent_files: Callable[[Request], list[tuple[str, str]]],
        by_hand: Callable[[], bool],
    ):
        self.approved, self.files, self.sent_files, self.by_hand = approved, files, sent_files, by_hand
        self.handles: set[str] = set()
        self.storage: set[str] = set()
        self.failed = False
        self.attached: set[str] = set()

    def missing(self) -> bool:
        """Whether a save failed, or a file was announced and never attached. Asked once per try."""
        missing = self.failed or not self.handles <= self.attached
        self.failed, self.attached = False, set(self.handles)
        return missing

    def permits(self, request: Request) -> bool:
        url = request.url
        if url in self.storage:
            sent = self.sent_files(request)
            return self._decide(bool(sent) and set(sent) <= self.files)
        if not hosts(url) or urlsplit(url).path != API:
            return False
        try:
            body = json.loads(request.post_data_buffer or b"")
            name, given = body["operationName"], body["variables"]
        except ValueError, KeyError, TypeError:
            return False
        if name == "ApiSetFormValue":
            return self._decide(all(self.approved(text) for text in _texts(given.get("value"))))
        if name == "ApiCreateFileUploadHandle":
            return self._decide(given.get("filename") in {file for file, _sha in self.files})
        if name in {"ApiSetFormValueToFile", "ApiSetFormValueToFiles"}:
            handles = given.get("fileHandles") or [given.get("fileHandle")]
            allowed = self._decide(all(handle is None or handle in self.handles for handle in handles))
            if allowed:
                self.attached.update(handle for handle in handles if handle)
            return allowed
        return False

    def _decide(self, confirmed: bool) -> bool:
        allowed = confirmed or self.by_hand()
        self.failed |= not allowed
        return allowed

    def observe(self, request: Request, reply: APIResponse) -> None:
        if not reply.ok:
            self.failed = True
            return
        if request.url in self.storage:
            return
        try:
            data = json.loads(reply.body())
            self.failed |= bool(data.get("errors"))
            found = (data.get("data") or {}).get("fileUploadHandle")
        except ValueError, AttributeError:
            return
        if found and urlsplit(found["url"]).scheme == "https":
            self.handles.add(found["handle"])
            self.storage.add(found["url"])
