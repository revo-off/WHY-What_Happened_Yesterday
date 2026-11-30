import json
import os
from pathlib import Path

from src import cli, collector, db, store

from .conftest import rss

NO_WAIT = lambda s: None  # noqa: E731  (les tests n'attendent jamais pour de vrai)


def run(conn, tmp_path, **kw):
    return collector.run(conn, str(tmp_path / "articles_bruts"), sleep=kw.pop("sleep", NO_WAIT), host_delay=0, **kw)


def files(tmp_path):
    return sorted(Path(tmp_path / "articles_bruts").rglob("*.json"))


def state(conn, id_):
    return conn.execute(
        "SELECT actif, echecs_consecutifs, derniere_reussite, etag, derniere_erreur FROM sources WHERE id = %s", (id_,)
    ).fetchone()


# --- stockage ---------------------------------------------------------------


def test_normalize_url_unifies_equivalent_links():
    a = store.normalize_url("HTTPS://Example.com/a/b/?utm_source=x&id=3#frag")
    assert a == "https://example.com/a/b?id=3"
    assert store.normalize_url("https://example.com/a/b?id=3") == a
    assert store.normalize_url(None) is None


def test_item_has_documented_fields(conn, site, add_source, tmp_path):
    site.set("/f", body=rss("un"))
    add_source("s", "/f")
    run(conn, tmp_path)
    item = json.loads(files(tmp_path)[0].read_text(encoding="utf-8"))
    assert set(item) == {"id", "source", "lien", "titre", "resume", "publie_le", "recupere_le", "rubrique", "payload"}
    assert item["source"] == "s" and item["lien"] == "https://example.com/un"
    assert item["rubrique"] == ["Politique"]
    assert item["publie_le"].startswith("2025-11-12T08:00:00")
    assert "content" not in item["payload"] and "title" in item["payload"]


def test_migrations_are_versioned_and_idempotent(conn):
    assert db.migrate(conn) == []  # déjà appliquées par la fixture
    assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY 1")] == ["001", "002"]


# --- idempotence ------------------------------------------------------------


def test_two_passes_create_no_duplicate(conn, site, add_source, tmp_path):
    site.set("/a", body=rss("x", "y", "z"))
    site.set("/b", body=rss("x", "w"))  # même lien « x » dans une autre source : légitime
    add_source("a", "/a")
    add_source("b", "/b")

    c1 = run(conn, tmp_path)
    after_first = files(tmp_path)
    c2 = run(conn, tmp_path)

    assert (c1.recus, c1.ecrits, c1.ignores) == (5, 5, 0)
    assert (c2.recus, c2.ecrits, c2.ignores) == (5, 0, 5)
    assert files(tmp_path) == after_first and len(after_first) == 5


def test_duplicate_inside_one_feed_is_written_once(conn, site, add_source, tmp_path):
    site.set("/a", body=rss("x", "x"))
    add_source("a", "/a")
    c = run(conn, tmp_path)
    assert (c.recus, c.ecrits, c.ignores) == (2, 1, 1)


# --- requêtes conditionnelles ----------------------------------------------


def test_etag_is_stored_and_sent_back_then_304(conn, site, add_source, tmp_path):
    site.set("/a", body=rss("x"), ETag='"v1"')
    add_source("a", "/a")

    run(conn, tmp_path)
    assert state(conn, "a")[3] == '"v1"'
    c2 = run(conn, tmp_path)

    assert site.seen[-1][1]["If-None-Match"] == '"v1"'
    assert "WHY-bot" in site.seen[-1][1]["User-Agent"]
    assert (c2.inchange, c2.ok, c2.recus) == (1, 0, 0)
    assert state(conn, "a")[1] == 0  # un 304 est une réussite


# --- reprise, backoff, sommeil ---------------------------------------------


def test_source_down_503_retries_with_growing_backoff_then_counts_a_failure(conn, site, add_source, tmp_path):
    site.set("/down", status=503)
    add_source("down", "/down")
    waits = []

    c = run(conn, tmp_path, sleep=waits.append)

    assert site.hits["/down"] == collector.MAX_TRIES  # 3 essais dans le run
    assert len(waits) == collector.MAX_TRIES - 1
    assert 2 <= waits[0] <= 2.5 and 4 <= waits[1] <= 5  # 2 s puis 4 s (+ jitter) : attente croissante
    assert c.echecs == 1
    actif, echecs, ok, _, err = state(conn, "down")
    assert (actif, echecs, ok, err) == (True, 1, None, "HTTP 503")


def test_source_goes_to_sleep_after_three_failed_runs_and_others_keep_working(conn, site, add_source, tmp_path):
    site.set("/down", status=503)
    site.set("/ok", body=rss("x"))
    add_source("down", "/down")
    add_source("ok", "/ok")

    for expected in (1, 2, 3):
        run(conn, tmp_path)
        assert state(conn, "down")[1] == expected
    assert state(conn, "down")[0] is False  # en sommeil
    assert state(conn, "ok")[:2] == (True, 0)

    hits = site.hits["/down"]
    c = run(conn, tmp_path)  # 4e run : la source endormie n'est plus appelée
    assert site.hits["/down"] == hits
    assert c.deja_endormies == 1 and c.sources == 1
    assert cli.status(conn) == 2  # visible : code retour non nul


def test_reactivate_wakes_source_up(conn, site, add_source, tmp_path, monkeypatch):
    site.set("/a", body=rss("x"))
    add_source("a", "/a", actif=False, echecs_consecutifs=3)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    assert cli.main(["reactivate", "a"]) == 0
    assert cli.main(["reactivate", "inconnue"]) == 1
    assert run(conn, tmp_path).ok == 1


def test_success_resets_failure_counter(conn, site, add_source, tmp_path):
    site.set("/a", status=503)
    add_source("a", "/a")
    run(conn, tmp_path)
    run(conn, tmp_path)
    assert state(conn, "a")[1] == 2

    site.set("/a", body=rss("x"))  # l'éditeur se rétablit
    run(conn, tmp_path)
    actif, echecs, ok, _, err = state(conn, "a")
    assert (actif, echecs, err) == (True, 0, None) and ok is not None


def test_404_is_permanent_no_retry(conn, site, add_source, tmp_path):
    add_source("gone", "/nope")
    run(conn, tmp_path)
    assert site.hits["/nope"] == 1
    assert state(conn, "gone")[1] == 1 and state(conn, "gone")[4] == "HTTP 404"


def test_unreadable_feed_is_a_failure_not_a_crash(conn, site, add_source, tmp_path):
    site.set("/junk", body=b"<html><body>pas un flux</body></html>")
    add_source("junk", "/junk")
    assert run(conn, tmp_path).echecs == 1
    assert files(tmp_path) == []


def test_connection_refused_is_transient(conn, add_source, tmp_path):
    conn.execute("INSERT INTO sources (id, nom, url_flux) VALUES ('dead', 'Dead', 'http://127.0.0.1:9/rss')")
    waits = []
    c = run(conn, tmp_path, sleep=waits.append)
    assert c.echecs == 1 and len(waits) == collector.MAX_TRIES - 1


def test_retry_after_header_is_honoured(conn, site, add_source, tmp_path):
    site.set("/slow", status=429, **{"Retry-After": "7"})
    add_source("slow", "/slow")
    waits = []
    run(conn, tmp_path, sleep=waits.append)
    assert waits[0] >= 7


def test_concurrent_run_is_refused(conn, site, add_source, tmp_path):
    site.set("/a", body=rss("x"))
    add_source("a", "/a")
    other = db.connect(os.environ["TEST_DATABASE_URL"])
    other.execute("SELECT pg_advisory_lock(%s)", (collector.LOCK_KEY,))  # un autre run est en cours
    try:
        assert run(conn, tmp_path) is None
        assert files(tmp_path) == []
    finally:
        other.close()
    assert run(conn, tmp_path).ecrits == 1  # verrou libéré


# --- journaux ---------------------------------------------------------------


def test_one_structured_log_line_per_source_plus_summary(conn, site, add_source, tmp_path, capsys):
    site.set("/a", body=rss("x", "y"))
    site.set("/down", status=500)
    add_source("a", "/a")
    add_source("down", "/down")

    run(conn, tmp_path)

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    per_source = {line["source"]: line for line in lines if line["evt"] == "source"}
    assert per_source["a"]["recus"] == 2 and per_source["a"]["ecrits"] == 2 and per_source["a"]["ignores"] == 0
    assert "duree_ms" in per_source["a"] and per_source["down"]["statut"] == "echec"
    summary = [line for line in lines if line["evt"] == "run"][0]
    assert (summary["sources"], summary["ok"], summary["echecs"], summary["ecrits"]) == (2, 1, 1, 2)


def test_seed_is_idempotent_and_keeps_state(conn, tmp_path):
    yml = tmp_path / "s.yml"
    yml.write_text("feeds:\n  - {id: a, name: A, url: 'http://x/a'}\n  - {id: b, name: B, url: null}\n", encoding="utf-8")
    assert cli.seed(conn, str(yml)) == 1
    conn.execute("UPDATE sources SET echecs_consecutifs = 2 WHERE id = 'a'")
    cli.seed(conn, str(yml))
    assert conn.execute("SELECT count(*), max(echecs_consecutifs) FROM sources").fetchone() == (1, 2)
