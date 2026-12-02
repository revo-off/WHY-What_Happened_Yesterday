"""Déclencheur HTTP interne (réseau compose, port non publié) : Cronicle l'appelle après le contrôle qualité.

POST /run     lance un run et répond quand il est fini : {"ok": bool, "run_id": ..., "nb_themes": ...}
GET  /health  200 si le processus répond
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import auto, job

_run_lock = threading.Lock()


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
        self._send(404, {"ok": False})

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"ok": False})
        if not _run_lock.acquire(blocking=False):
            return self._send(409, {"ok": False, "erreur": "un run est déjà en cours"})
        try:
            self._send(200, auto.apres_run(job.executer()))
        except Exception as ex:  # noqa: BLE001 - on répond toujours, Cronicle doit voir l'échec
            job.log(evt="themes_erreur", niveau="ERROR", erreur=f"{type(ex).__name__}: {ex}")
            self._send(500, {"ok": False, "erreur": f"{type(ex).__name__}: {ex}"})
        finally:
            _run_lock.release()

    def log_message(self, *args):
        pass


def main():
    port = int(os.getenv("PORT", "8080"))
    job.log(evt="demarrage", service="themes", port=port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 - réseau compose uniquement


if __name__ == "__main__":
    main()
