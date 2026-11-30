"""Déclencheur HTTP interne (réseau compose, port non publié) : c'est Cronicle qui l'appelle toutes les 30 min.

POST /run     lance une collecte et répond quand elle est finie : {"ok": bool, "compteurs": {...}, "endormies": [...]}
GET  /status  état des sources ; 503 si au moins une dort (sonde Uptime Kuma : « quelqu'un le voit »)
GET  /health  200 si le processus répond
"""
import json
import os
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import cli, collector, db

_run_lock = threading.Lock()


def sleeping(conn):
    return [r[0] for r in conn.execute("SELECT id FROM sources WHERE NOT actif ORDER BY id")]


def sources_state(conn):
    cur = conn.execute(
        "SELECT id, actif, echecs_consecutifs, derniere_reussite, derniere_erreur FROM sources ORDER BY id"
    )
    return [
        {"id": i, "actif": a, "echecs_consecutifs": n, "derniere_reussite": ok.isoformat() if ok else None, "erreur": e}
        for i, a, n, ok, e in cur
    ]


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True})
        if self.path == "/status":
            with db.connect() as conn:
                state = sources_state(conn)
            asleep = [s["id"] for s in state if not s["actif"]]
            return self._send(503 if asleep else 200, {"ok": not asleep, "endormies": asleep, "sources": state})
        self._send(404, {"ok": False})

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"ok": False})
        if not _run_lock.acquire(blocking=False):
            return self._send(409, {"ok": False, "erreur": "une collecte est déjà en cours"})
        try:
            with db.connect() as conn:
                counters = cli.run_all(conn)
                if counters is None:
                    return self._send(409, {"ok": False, "erreur": "une collecte est déjà en cours"})
                # ok=false uniquement si TOUT a échoué (panne générale) ; une source en panne est suivie via /status
                ok = counters.sources == 0 or counters.echecs < counters.sources
                self._send(200, {"ok": ok, "compteurs": asdict(counters), "endormies": sleeping(conn)})
        except Exception as ex:  # noqa: BLE001 - on répond toujours, Cronicle doit voir l'échec
            collector.log(evt="run_erreur", niveau="ERROR", erreur=f"{type(ex).__name__}: {ex}")
            self._send(500, {"ok": False, "erreur": f"{type(ex).__name__}: {ex}"})
        finally:
            _run_lock.release()

    def log_message(self, *args):
        pass


def main():
    port = int(os.getenv("PORT", "8080"))
    with db.connect() as conn:  # le schéma est prêt dès le démarrage, et un échec de base se voit tout de suite
        db.migrate(conn)
        cli.seed(conn)
    collector.log(evt="demarrage", port=port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 - réseau compose uniquement


if __name__ == "__main__":
    main()
