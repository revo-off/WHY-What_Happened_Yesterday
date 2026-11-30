"""Fixtures de la collecte : Postgres jetable (TEST_DATABASE_URL) et serveur HTTP local qui joue les éditeurs."""
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src import db

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Test</title>
{items}
</channel></rss>"""
ITEM = """<item><title>{t}</title><link>{link}</link><description>Resume {t}</description>
<pubDate>Wed, 12 Nov 2025 08:00:00 GMT</pubDate><category>Politique</category><guid>{link}</guid></item>"""


def rss(*slugs):
    return RSS.format(items="".join(ITEM.format(t=s, link=f"https://example.com/{s}") for s in slugs)).encode()


class FakeSite:
    """Serveur local : routes[path] = (status, body, headers) ; hits[path] = nombre de requêtes ; seen = en-têtes reçus."""

    def __init__(self):
        self.routes, self.hits, self.seen = {}, {}, []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                site.hits[self.path] = site.hits.get(self.path, 0) + 1
                site.seen.append((self.path, dict(self.headers)))
                status, body, headers = site.routes.get(self.path, (404, b"", {}))
                if status == 200 and headers.get("ETag") and self.headers.get("If-None-Match") == headers["ETag"]:
                    status, body = 304, b""
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def set(self, path, status=200, body=b"", **headers):
        self.routes[path] = (status, body, headers)


@pytest.fixture
def site():
    s = FakeSite()
    yield s
    s.server.shutdown()


@pytest.fixture
def conn():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL non défini (Postgres requis)")
    c = db.connect(url)
    c.execute("DROP SCHEMA public CASCADE")
    c.execute("CREATE SCHEMA public")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def add_source(conn, site):
    def _add(id_, path, **cols):
        conn.execute("INSERT INTO sources (id, nom, url_flux) VALUES (%s, %s, %s)", (id_, id_.title(), site.url + path))
        for k, v in cols.items():
            conn.execute(f"UPDATE sources SET {k} = %s WHERE id = %s", (v, id_))

    return _add
