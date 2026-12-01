"""Alerte par mail quand un contrôle de données est faux.

Le mail part via l'API Resend (https://resend.com), avec RESEND_API_KEY, ALERT_MAIL_FROM et ALERT_MAIL_TO
(plusieurs destinataires séparés par des virgules), dans .env. Sans clé ou sans destinataire : rien n'est envoyé,
le statut le dit.

Anti-bruit : on n'envoie qu'à la première apparition d'un problème, quand l'ensemble des contrôles faux change,
ou au bout de ALERT_REPEAT_HOURS. Un problème permanent ne produit donc pas un mail toutes les 30 minutes.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config as C


def signature(controles_ko):
    """Identité du problème : le nom du contrôle, ou sa clé `cle` s'il doit distinguer les sources et les jours."""
    return "|".join(sorted(c.get("cle", c["contrôle"]) for c in controles_ko))


def message(controles_ko, stats, jour, rapport=None):
    sujet = f"[WHY] Qualité des données : {len(controles_ko)} contrôle(s) en échec ({jour})"
    lignes = [f"{len(controles_ko)} contrôle(s) de données faux :", ""]
    for c in controles_ko:
        suite = f" — {c['détail']}" if c.get("détail") else ""
        lignes.append(f"- {c['contrôle']} : {c['valeur']} (seuil {c['seuil']}){suite}")
    lignes += ["", f"Entrés : {stats['entrees']} · gardés : {stats['gardes']} · rejetés : {stats['rejetes']}"]
    top = stats["top_regles"][stats["top_regles"] > 0]
    if len(top):
        lignes.append("Top rejets : " + ", ".join(f"{r} ({n})" for r, n in top.items()))
    if rapport:
        lignes.append(f"Rapport : {rapport}")
    return sujet, "\n".join(lignes)


def _destinataires():
    return [a.strip() for a in C.ALERT_MAIL_TO.split(",") if a.strip()]


def envoyer(sujet, corps):
    """Envoie le mail par l'API Resend. Lève une exception si Resend répond une erreur."""
    resp = requests.post(
        C.RESEND_API_URL,
        headers={"Authorization": f"Bearer {C.RESEND_API_KEY}"},
        json={"from": C.ALERT_MAIL_FROM, "to": _destinataires(), "subject": sujet, "text": corps},
        timeout=15,
    )
    if not resp.ok:  # le corps de la réponse dit pourquoi (domaine non vérifié, clé invalide...)
        raise RuntimeError(f"Resend HTTP {resp.status_code}: {resp.text}")


def _lire_etat():
    try:
        return json.loads(Path(C.ALERT_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ecrire_etat(sig, maintenant):
    p = Path(C.ALERT_STATE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"signature": sig, "ts": maintenant.isoformat()}), encoding="utf-8")


def alerter(controles_ko, stats, jour, rapport=None, maintenant=None):
    """Envoie le mail si nécessaire. Renvoie un statut :
    aucun_probleme | non_configure | deja_signale | envoye | echec_envoi: <raison>"""
    maintenant = maintenant or datetime.now(timezone.utc)
    sig = signature(controles_ko)
    etat = _lire_etat()
    if not controles_ko:
        if etat.get("signature"):
            _ecrire_etat("", maintenant)  # retour à la normale : une récidive alertera de nouveau
        return "aucun_probleme"
    if not C.RESEND_API_KEY or not _destinataires():
        return "non_configure"
    if etat.get("signature") == sig:
        try:
            age_h = (maintenant - datetime.fromisoformat(etat["ts"])).total_seconds() / 3600
        except (KeyError, ValueError):
            age_h = C.ALERT_REPEAT_HOURS
        if age_h < C.ALERT_REPEAT_HOURS:
            return "deja_signale"
    sujet, corps = message(controles_ko, stats, jour, rapport)
    try:
        envoyer(sujet, corps)
    except Exception as ex:  # noqa: BLE001 - l'échec d'envoi se voit dans le statut et les journaux, jamais en plantant
        return f"echec_envoi: {type(ex).__name__}: {ex}"[:200]
    _ecrire_etat(sig, maintenant)
    return "envoye"
