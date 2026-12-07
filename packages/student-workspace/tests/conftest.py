from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace


@contextmanager
def mock_form(content):
    posts = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            self.reply(200, content)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            posts.append((self.path, raw))
            self.reply(200, b"<p>Thank you for applying.</p>")

        def reply(self, status, content):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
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
