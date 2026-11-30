"""Déclencheur HTTP interne (réseau compose, port non publié) : Cronicle l'appelle après chaque collecte.

POST /run       lance le contrôle qualité et répond quand il est fini : {"ok": bool, "entres": ..., "controles_ko": [...]}
GET  /metrics   chiffres du dernier passage au format Prometheus
GET  /health    200 si le processus répond
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import job

_run_lock = threading.Lock()


def _label(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"')


def metrics_text(dernier):
    """Format texte Prometheus. Vide tant qu'aucun passage n'a eu lieu."""
    if not dernier:
        return "# aucun passage de contrôle qualité depuis le démarrage\n"
    st, out = dernier["stats"], []
    out += ["# TYPE why_qualite_items gauge"]
    out += [f'why_qualite_items{{etat="{etat}"}} {st[cle]}' for etat, cle in
            (("entres", "entrees"), ("gardes", "gardes"), ("rejetes", "rejetes"))]
    out += ["# TYPE why_qualite_rejets gauge"]
    out += [f'why_qualite_rejets{{regle="{r}"}} {int(n)}' for r, n in st["par_regle"].items()]
    out += ["# TYPE why_qualite_taux_rejet_source gauge"]
    out += [f'why_qualite_taux_rejet_source{{source="{_label(s)}"}} {t:.4f}' for s, t in st["par_source"]["taux_rejet"].items()]
    out += ["# TYPE why_qualite_controle_ok gauge"]
    out += [f'why_qualite_controle_ok{{controle="{_label(c["contrôle"])}"}} {int(c["ok"])}' for c in dernier["controles"]]
    out += ["# TYPE why_qualite_derniere_execution_timestamp_seconds gauge",
            f"why_qualite_derniere_execution_timestamp_seconds {dernier['ts']:.0f}"]
    return "\n".join(out) + "\n"


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload, content_type="application/json; charset=utf-8"):
        body = payload.encode() if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True})
        if self.path == "/metrics":
            return self._send(200, metrics_text(job.DERNIER), "text/plain; version=0.0.4; charset=utf-8")
        self._send(404, {"ok": False})

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"ok": False})
        if not _run_lock.acquire(blocking=False):
            return self._send(409, {"ok": False, "erreur": "un contrôle est déjà en cours"})
        try:
            self._send(200, job.executer())
        except Exception as ex:  # noqa: BLE001 - on répond toujours, Cronicle doit voir l'échec
            job.log(evt="qualite_erreur", niveau="ERROR", erreur=f"{type(ex).__name__}: {ex}")
            self._send(500, {"ok": False, "erreur": f"{type(ex).__name__}: {ex}"})
        finally:
            _run_lock.release()

    def log_message(self, *args):
        pass


def main():
    port = int(os.getenv("PORT", "8080"))
    job.log(evt="demarrage", service="quality", port=port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 - réseau compose uniquement


if __name__ == "__main__":
    main()
