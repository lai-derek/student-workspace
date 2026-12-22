"""The desktop window's move from its status page to the app must arrive signed in.

The shell shows "Opening your workspace…" from its own site (http://tauri.localhost), starts
`serve --app`, then sends the window to the launch address. That address sets the session
cookie (SameSite=Strict) and redirects to the app. The move must be one the shell starts
(`window.navigate`), as a browser-started navigation is: a script in the status page starting it
(`location.replace`) makes the redirect a cross-site request, the cookie stays behind, and the
student gets the 401 page. These tests drive Chrome and Edge, as the window's WebView2 is Edge.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from playwright.sync_api import sync_playwright

from student_workspace.web.security import SESSION_START_PATH
from test_app_launch import first_line, start, workspace

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the desktop window runs on Windows")

STATUS_PAGE = "<!doctype html><title>Student Workspace</title><p>Opening your workspace…".encode()


class _Status(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(STATUS_PAGE)

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def launch(tmp_path):
    """The status page on tauri.localhost and a real `serve --app`, as the shell has them."""
    status = ThreadingHTTPServer(("127.0.0.1", 0), _Status)
    Thread(target=status.serve_forever, daemon=True).start()
    process = start(workspace(tmp_path))
    try:
        _marker, ready = first_line(process)
        port = ready["port"]
        yield {
            "status": f"http://tauri.localhost:{status.server_address[1]}/",
            "launch": f"http://127.0.0.1:{port}{SESSION_START_PATH}?token={ready['token']}",
            "home": f"http://127.0.0.1:{port}/",
        }
    finally:
        status.shutdown()
        status.server_close()
        # Stop the server as the shell does, by closing its stdin, so it shuts down cleanly and
        # leaves nothing running for the tests after it; kill it only if it doesn't stop.
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=40)
        except Exception:  # noqa: BLE001 - killed below either way
            pass
        finally:
            process.kill()
            process.wait(timeout=10)


def _page(playwright, channel):
    browser = playwright.chromium.launch(
        channel=channel,
        headless=True,
        # tauri.localhost is the status page's own site; it is served here from this computer.
        args=["--host-resolver-rules=MAP tauri.localhost 127.0.0.1"],
    )
    page = browser.new_page()
    return browser, page


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_the_shell_started_move_from_the_status_page_opens_the_app(launch, channel):
    with sync_playwright() as playwright:
        browser, page = _page(playwright, channel)
        try:
            page.goto(launch["status"])
            assert "Opening your workspace" in page.content()
            # What `window.navigate` does: a navigation the browser starts, not the page.
            with page.expect_response(launch["home"]) as arrived:
                page.goto(launch["launch"])
            assert arrived.value.status == 200
            assert page.url == launch["home"]
            assert "Open Student Workspace from the Start menu" not in arrived.value.text()
        finally:
            browser.close()


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_a_script_started_move_from_the_status_page_is_refused(launch, channel):
    """The `location.replace` launch that shipped once: it must not come back."""
    with sync_playwright() as playwright:
        browser, page = _page(playwright, channel)
        try:
            page.goto(launch["status"])
            with page.expect_response(launch["home"]) as arrived:
                page.evaluate(f"window.location.replace({json.dumps(launch['launch'])})")
            assert arrived.value.status == 401
            # The 401 page's own text; the page may still be loading it.
            assert "Open Student Workspace from the Start menu" in arrived.value.text()
        finally:
            browser.close()
