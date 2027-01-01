import os
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest


def pytest_collection_modifyitems(config, items):
    """A run on a chosen AI connection (see test_ai_foundation) is only of the tests that use one."""
    if os.environ.get("STUDENT_WORKSPACE_TEST_AI"):
        chosen = [item for item in items if "wire" in item.fixturenames]
        config.hook.pytest_deselected(items=[item for item in items if item not in chosen])
        items[:] = chosen


@pytest.fixture(autouse=True)
def synthetic_packages(tmp_path, monkeypatch):
    """Tool folders a test makes in tmp_path are found as if the app included them."""
    monkeypatch.setenv("STUDENT_WORKSPACE_PACKAGES", str(tmp_path))


@pytest.fixture(autouse=True)
def no_real_connections(tmp_path_factory, monkeypatch):
    """A test never reads or changes this computer's saved AI connection or web search key, so none
    makes a real model call or search."""
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path_factory.mktemp("local-app-data")))


@pytest.fixture(autouse=True)
def headless_scout_browser(monkeypatch):
    """The scout's browser window is hidden in tests; it is otherwise the app's own (headed) profile."""
    from student_workspace import form_browser

    def launch(playwright, root):
        profile = form_browser.profile_for(root)
        profile.mkdir(parents=True, exist_ok=True)
        for channel in ("chrome", "msedge"):
            try:
                context = form_browser.open_profile(
                    playwright,
                    profile,
                    channel=channel,
                    headless=True,
                    service_workers="block",
                    accept_downloads=False,
                    viewport={"width": 1160, "height": 900},
                )
                return context, channel
            except Exception:
                if channel == "msedge":
                    raise
        raise AssertionError("unreachable")

    monkeypatch.setattr(form_browser, "launch", launch)
    yield
    from student_workspace import scout

    # A scout paused for the student keeps its browser open; no test leaves one behind.
    with scout._REGISTRY:
        handles = list(scout._HANDLES.values())
        scout._HANDLES.clear()
    for handle in handles:
        handle.close()


@pytest.fixture(autouse=True)
def show_browser_errors(monkeypatch):
    """Print the error behind the app's general browser message, so a failed test shows its cause.

    Only tests do this: a Playwright error can quote the value of a field.
    """
    from student_workspace import diagnostics

    classify = diagnostics.classify_error

    def shown(root, exc, **options):
        if exc is not None:
            traceback.print_exception(exc)
        return classify(root, exc, **options)

    monkeypatch.setattr(diagnostics, "classify_error", shown)


@pytest.fixture(autouse=True)
def no_background_preparation(monkeypatch):
    """Creating an application starts no preparation unless a test turns it on; no job outlives its test."""
    from student_workspace import preparation

    monkeypatch.setattr(preparation, "AUTO_PREPARE_DEFAULT", False)
    yield
    with preparation._MANAGERS_LOCK:
        managers = list(preparation._MANAGERS.values())
        preparation._MANAGERS.clear()
    for manager in managers:
        for application_id in list(manager._threads):
            manager.wait(application_id, timeout=60)


@contextmanager
def mock_form(content, *, get=None, post=None, posts=None, cors=False):
    if posts is None:
        posts = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if get is None:
                self.reply(200, content)
            else:
                self.reply(*get(self.path))

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            posts.append((self.path, raw))
            if post is None:
                self.reply(200, b"<p>Thank you for applying.</p>")
            else:
                self.reply(*post(self.path))

        def do_OPTIONS(self):
            self.reply(204, b"")

        def reply(self, status, content, media_type="text/html; charset=utf-8", location=None):
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", media_type)
            if cors:
                self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS, POST")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as site:
        thread = Thread(target=site.serve_forever)
        thread.start()
        try:
            yield SimpleNamespace(url=f"http://127.0.0.1:{site.server_port}", posts=posts)
        finally:
            site.shutdown()
            thread.join()
