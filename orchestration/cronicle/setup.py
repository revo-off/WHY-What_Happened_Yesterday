"""Planning de la collecte et du contrôle qualité, décrit en code. Idempotent : crée les événements Cronicle ou les met à jour.

    docker compose up -d --build
    python orchestration/cronicle/setup.py        # depuis l'hôte ; CRONICLE_URL / CRONICLE_USER / CRONICLE_PASSWORD

Trois événements, enchaînés :
  1. collecte_rss     appelle http://ingest:8080/run toutes les 30 minutes (:00 et :30, Europe/Paris) -> data/bronze
  2. qualite_donnees  appelle http://quality:8080/run dès que la collecte est terminée (chaîne Cronicle, pas de
                      planning propre) -> règles R01-R11, data/silver, rapports/, mail si un contrôle est faux
  3. themes_du_jour   appelle http://themes:8080/run après le contrôle qualité, réussi ou non (un contrôle faux
                      n'empêche pas de produire le silver ; son résultat est noté dans le run) -> table runs, themes
Rien à configurer à la main dans l'interface. Pas de dépendance : bibliothèque standard uniquement.
"""
import json
import os
import sys
import time
import urllib.request

BASE = os.getenv("CRONICLE_URL", "http://localhost:3012")
USER = os.getenv("CRONICLE_USER", "admin")
PASSWORD = os.getenv("CRONICLE_PASSWORD", "admin")  # à changer (cf. README) puis à passer ici

COLLECTE = {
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
    "chain": "qualite_donnees",  # la collecte terminée avec succès déclenche le contrôle qualité
    "notes": "Géré par orchestration/cronicle/setup.py : ne pas modifier à la main, relancer le script.",
}

QUALITE = {
    "id": "qualite_donnees",
    "title": "Contrôle qualité des données (après chaque collecte)",
    "enabled": 1,
    "category": "general",
    "target": "maingrp",
    "plugin": "urlplug",
    "params": {
        "method": "POST",
        "url": "http://quality:8080/run",
        "headers": "",
        "data": "",
        "timeout": "300",
        "follow": 0,
        "ssl_cert_bypass": 0,
        "success_match": "",
        "error_match": '"ok": false',  # ok=false si un contrôle de données est faux (ou HTTP 5xx/409) : le job est rouge
    },
    "timing": False,  # pas de planning propre : lancé par la chaîne de collecte_rss (ou à la main depuis l'interface)
    "timezone": "Europe/Paris",
    "timeout": 600,
    "retries": 0,  # inutile de relancer : le mail d'alerte n'est de toute façon envoyé qu'une fois par problème
    "chain": "themes_du_jour",
    "chain_error": "themes_du_jour",  # contrôle faux : les thèmes sont quand même calculés
    "multiplex": 0,
    "queue": 0,
    "notes": "Géré par orchestration/cronicle/setup.py : ne pas modifier à la main, relancer le script. "
             "Mail (Resend) : RESEND_API_KEY / ALERT_MAIL_TO dans .env.",
}

THEMES = {
    "id": "themes_du_jour",
    "title": "Thèmes du jour (après le contrôle qualité)",
    "enabled": 1,
    "category": "general",
    "target": "maingrp",
    "plugin": "urlplug",
    "params": {
        "method": "POST",
        "url": "http://themes:8080/run",
        "headers": "",
        "data": "",
        "timeout": "600",
        "follow": 0,
        "ssl_cert_bypass": 0,
        "success_match": "",
        "error_match": '"ok": false',  # run en échec (raison dans la table runs) : le job est rouge
    },
    "timing": False,  # lancé par la chaîne de qualite_donnees (ou à la main depuis l'interface)
    "timezone": "Europe/Paris",
    "timeout": 900,
    "retries": 0,  # le passage suivant (30 min) refait un run complet
    "multiplex": 0,
    "queue": 0,
    "notes": "Géré par orchestration/cronicle/setup.py : ne pas modifier à la main, relancer le script.",
}

EVENTS = [THEMES, QUALITE, COLLECTE]  # la cible d'une chaîne est créée avant l'événement qui la déclenche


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
    for event in EVENTS:
        exists = call("app/get_event/v1", {"id": event["id"]}, session).get("code") == 0
        result = call("app/update_event/v1" if exists else "app/create_event/v1", event, session)
        if result.get("code") != 0:
            sys.exit(f"échec ({event['id']}) : {result.get('description')}")
        planning = "par chaînage" if not event["timing"] else "toutes les 30 min"
        print(f"événement {event['id']} {'mis à jour' if exists else 'créé'} : {planning} -> {event['params']['url']}")


if __name__ == "__main__":
    main()
