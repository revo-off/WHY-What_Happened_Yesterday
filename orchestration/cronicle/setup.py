"""Planning de la collecte, décrit en code. Idempotent : crée l'événement Cronicle ou le met à jour.

    docker compose up -d --build
    python orchestration/cronicle/setup.py        # depuis l'hôte ; CRONICLE_URL / CRONICLE_USER / CRONICLE_PASSWORD

L'événement appelle le déclencheur HTTP interne du collecteur (http://ingest:8080/run) toutes les 30 minutes,
à :00 et :30, fuseau Europe/Paris. Rien à configurer à la main dans l'interface.
Pas de dépendance : bibliothèque standard uniquement.
"""
import json
import os
import sys
import time
import urllib.request

BASE = os.getenv("CRONICLE_URL", "http://localhost:3012")
USER = os.getenv("CRONICLE_USER", "admin")
PASSWORD = os.getenv("CRONICLE_PASSWORD", "admin")  # à changer (cf. README) puis à passer ici

EVENT = {
    "id": "collecte_rss",
    "title": "Collecte RSS (toutes les 30 min)",
    "enabled": 1,
    "category": "general",
    "target": "maingrp",
    "plugin": "urlplug",
    "params": {
        "method": "POST",
        "url": "http://ingest:8080/run",
        "headers": "",
        "data": "",
        "timeout": "600",  # une collecte complète dure de quelques secondes à ~2 min (backoff compris)
        "follow": 0,
        "ssl_cert_bypass": 0,
        "success_match": "",
        "error_match": '"ok": false',  # le collecteur répond ok=false si TOUTES les sources échouent, ou HTTP 5xx/409
    },
    "timing": {"minutes": [0, 30]},
    "timezone": "Europe/Paris",
    "timeout": 900,  # Cronicle abandonne le job au bout de 15 min
    "retries": 1,  # une relance si le job échoue (l'ingestion est idempotente, relancer ne coûte rien)
    "retry_delay": 120,
    "catch_up": 0,  # après une coupure on ne rattrape pas 48 passages : le suivant suffit (les flux ont tout l'historique récent)
    "multiplex": 0,
    "queue": 0,
    "notes": "Géré par orchestration/cronicle/setup.py : ne pas modifier à la main, relancer le script.",
}


def call(path, payload=None, session=None):
    data = json.dumps({**(payload or {}), **({"session_id": session} if session else {})}).encode()
    req = urllib.request.Request(f"{BASE}/api/{path}", data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def wait_ready(tries=30):
    for _ in range(tries):
        try:
            urllib.request.urlopen(f"{BASE}/api/app/ping", timeout=3)
            return
        except Exception:  # noqa: BLE001 - Cronicle démarre en quelques secondes
            time.sleep(2)
    sys.exit(f"Cronicle injoignable sur {BASE}")


def main():
    wait_ready()
    login = call("user/login", {"username": USER, "password": PASSWORD})
    if login.get("code") != 0:
        sys.exit(f"connexion refusée : {login.get('description')}")
    session = login["session_id"]
    exists = call("app/get_event/v1", {"id": EVENT["id"]}, session).get("code") == 0
    result = call("app/update_event/v1" if exists else "app/create_event/v1", EVENT, session)
    if result.get("code") != 0:
        sys.exit(f"échec : {result.get('description')}")
    print(f"événement {EVENT['id']} {'mis à jour' if exists else 'créé'} : toutes les 30 min -> {EVENT['params']['url']}")


if __name__ == "__main__":
    main()
