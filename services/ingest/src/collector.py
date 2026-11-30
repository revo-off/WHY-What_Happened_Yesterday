"""Collecteur multi-sources : requêtes conditionnelles, backoff, journaux structurés, mise en sommeil.

Vocabulaire des erreurs
- transitoire : timeout, erreur réseau, 429, 5xx  -> réessayée avec attente croissante (backoff exponentiel)
- permanente  : autre 4xx (404, 410...), flux illisible -> pas de nouvel essai dans le run
Dans les deux cas, un run qui échoue ajoute 1 à echecs_consecutifs ; à MAX_ECHECS la source est mise en sommeil.
"""
import json
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

import feedparser
import requests

from . import store

# Le bot se nomme (politesse). Pas de « +url » : le pare-feu de lunion.fr renvoie 403 dès qu'il y en a une (testé).
UA = "Mozilla/5.0 (compatible; WHY-bot/0.2)"
TIMEOUT = (10, 20)  # (connexion, lecture) en secondes
MAX_TRIES = 3  # tentatives par source et par run, sur erreur transitoire
BACKOFF_BASE = 2.0  # 2 s, 4 s, ...
BACKOFF_CAP = 60.0
MAX_ECHECS = 3  # échecs de runs consécutifs avant sommeil
HOST_DELAY = 1.0  # pause minimale entre deux requêtes vers le même éditeur
LOCK_KEY = 727_001  # verrou consultatif Postgres : un seul run de collecte à la fois


class Transient(Exception):
    def __init__(self, msg, retry_after=None):
        super().__init__(msg)
        self.retry_after = retry_after


class Permanent(Exception):
    pass


@dataclass
class Result:
    statut: str  # ok | inchange | echec
    http: int | None = None
    recus: int = 0
    ecrits: int = 0
    ignores: int = 0
    tentatives: int = 1
    erreur: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    type: str | None = None
    sommeil: bool = False
    duree_ms: int = 0


@dataclass
class Counters:
    sources: int = 0
    ok: int = 0
    inchange: int = 0
    echecs: int = 0
    endormies_ce_run: int = 0
    deja_endormies: int = 0
    recus: int = 0
    ecrits: int = 0
    ignores: int = 0


def log(**fields):
    """Une ligne JSON par événement, sur stdout (Cronicle la capture) et dans LOG_FILE si défini."""
    line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}, ensure_ascii=False)
    print(line, flush=True)
    path = os.getenv("LOG_FILE", "")
    if path:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _retry_after(resp):
    try:
        return min(float(resp.headers.get("Retry-After", "")), BACKOFF_CAP)
    except ValueError:
        return None


def fetch_once(src, session):
    """Une requête. Renvoie (réponse, flux) ; flux=None si 304. Lève Transient / Permanent."""
    headers = {"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"}
    if src["etag"]:
        headers["If-None-Match"] = src["etag"]
    if src["last_modified"]:
        headers["If-Modified-Since"] = src["last_modified"]
    try:
        resp = session.get(src["url_flux"], headers=headers, timeout=TIMEOUT)
    except (requests.Timeout, requests.ConnectionError) as ex:
        raise Transient(f"{type(ex).__name__}: {ex}"[:200]) from ex
    if resp.status_code == 304:
        return resp, None
    if resp.status_code == 429 or resp.status_code >= 500:
        raise Transient(f"HTTP {resp.status_code}", _retry_after(resp))
    if resp.status_code >= 400:
        raise Permanent(f"HTTP {resp.status_code}")
    feed = feedparser.parse(resp.content)
    if not feed.version:  # ni RSS ni Atom reconnu (page HTML d'erreur, de login...) : ce n'est pas un flux vide
        raise Permanent("flux illisible : ni RSS ni Atom")
    if not feed.entries and feed.bozo:
        raise Permanent(f"flux illisible : {type(feed.bozo_exception).__name__}")
    return resp, feed


def collect_source(src, session, root, now=None, sleep=time.sleep):
    """Collecte une source (avec retries). N'écrit pas en base : renvoie un Result que run() applique."""
    t0 = time.monotonic()
    now = now or datetime.now(timezone.utc)
    res = Result(statut="echec", tentatives=0)
    for attempt in range(1, MAX_TRIES + 1):
        res.tentatives = attempt
        try:
            resp, feed = fetch_once(src, session)
        except Transient as ex:
            res.erreur = str(ex)
            if attempt < MAX_TRIES:
                wait = ex.retry_after or min(BACKOFF_BASE * 2 ** (attempt - 1), BACKOFF_CAP)
                sleep(wait + random.uniform(0, 0.25 * wait))
                continue
            break
        except Permanent as ex:
            res.erreur = str(ex)
            break
        res.http = resp.status_code
        res.erreur = None
        if feed is None:
            res.statut = "inchange"
        else:
            res.statut = "ok"
            res.etag = resp.headers.get("ETag")
            res.last_modified = resp.headers.get("Last-Modified")
            res.type = "atom" if feed.version.startswith("atom") else "rss"
            for entry in feed.entries:
                item = store.build_item(src["id"], entry, now)
                if item is None:
                    continue
                res.recus += 1
                if store.write_item(root, item):
                    res.ecrits += 1
                else:
                    res.ignores += 1
        break
    res.duree_ms = int((time.monotonic() - t0) * 1000)
    return res


def load_active(conn):
    cur = conn.execute(
        "SELECT id, nom, url_flux, etag, last_modified, echecs_consecutifs FROM sources WHERE actif ORDER BY id"
    )
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def apply_result(conn, src, res):
    """Met à jour l'état de la source. Renvoie True si elle vient d'être mise en sommeil."""
    if res.statut == "echec":
        n = src["echecs_consecutifs"] + 1
        sommeil = n >= MAX_ECHECS
        conn.execute(
            "UPDATE sources SET echecs_consecutifs = %s, derniere_erreur = %s, actif = %s, "
            "en_sommeil_depuis = CASE WHEN %s THEN now() ELSE en_sommeil_depuis END WHERE id = %s",
            (n, res.erreur, not sommeil, sommeil, src["id"]),
        )
        return sommeil
    if res.statut == "ok":  # 200 : on mémorise les validateurs reçus (ou on les oublie si le serveur n'en donne plus)
        conn.execute("UPDATE sources SET etag = %s, last_modified = %s WHERE id = %s",
                     (res.etag, res.last_modified, src["id"]))
    conn.execute(
        "UPDATE sources SET echecs_consecutifs = 0, derniere_erreur = NULL, derniere_reussite = now(), "
        "type = COALESCE(%s, type) WHERE id = %s",
        (res.type, src["id"]),
    )
    return False


def run(conn, root, session=None, sleep=time.sleep, host_delay=HOST_DELAY, now=None):
    """Un passage sur toutes les sources actives. Renvoie les compteurs, ou None si un autre run est en cours."""
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        log(evt="run_ignore", raison="un autre run est en cours")
        return None
    try:
        session = session or requests.Session()
        t0 = time.monotonic()
        c = Counters()
        c.deja_endormies = conn.execute("SELECT count(*) FROM sources WHERE NOT actif").fetchone()[0]
        last_hit = {}
        for src in load_active(conn):
            host = urlsplit(src["url_flux"]).netloc
            gap = host_delay - (time.monotonic() - last_hit.get(host, -1e9))
            if gap > 0:  # politesse : jamais deux requêtes rapprochées vers le même éditeur
                sleep(gap)
            res = collect_source(src, session, root, now=now, sleep=sleep)
            last_hit[host] = time.monotonic()
            res.sommeil = apply_result(conn, src, res)
            c.sources += 1
            c.recus += res.recus
            c.ecrits += res.ecrits
            c.ignores += res.ignores
            if res.statut == "echec":
                c.echecs += 1
            elif res.statut == "ok":
                c.ok += 1
            else:
                c.inchange += 1
            c.endormies_ce_run += res.sommeil
            log(evt="source", source=src["id"], statut=res.statut, http=res.http, recus=res.recus, ecrits=res.ecrits,
                ignores=res.ignores, tentatives=res.tentatives, duree_ms=res.duree_ms, erreur=res.erreur,
                echecs_consecutifs=src["echecs_consecutifs"] + 1 if res.statut == "echec" else 0)
            if res.sommeil:
                log(evt="source_en_sommeil", niveau="WARNING", source=src["id"], erreur=res.erreur,
                    echecs=MAX_ECHECS, action=f"corriger l'URL puis : python -m src.cli reactivate {src['id']}")
        log(evt="run", **vars(c), duree_ms=int((time.monotonic() - t0) * 1000))
        return c
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
