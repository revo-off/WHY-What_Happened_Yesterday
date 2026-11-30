"""Une exécution complète du contrôle qualité : bronze -> règles -> sorties -> contrôles -> rapport -> alerte."""
import json
import os
import time
from datetime import datetime, timezone

import pandas as pd

from . import alert, checks, pipeline, report
from . import config as C

DERNIER = {}  # chiffres du dernier passage, relus par GET /metrics


def log(**fields):
    """Une ligne JSON par événement, sur stdout (Cronicle la capture) et dans LOG_FILE."""
    ligne = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}, ensure_ascii=False)
    print(ligne, flush=True)
    if C.LOG_FILE:
        os.makedirs(os.path.dirname(C.LOG_FILE) or ".", exist_ok=True)
        with open(C.LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(ligne + "\n")


def executer():
    """Renvoie un résumé JSON-sérialisable. ok=False si un contrôle de données est faux (Cronicle le voit)."""
    t0 = time.monotonic()
    brut, df, touches, repares = pipeline.traiter()
    if df.empty:
        log(evt="qualite_vide", niveau="ERROR", erreur=f"aucun item brut sous {C.BRONZE_DIR}")
        return {"ok": False, "erreur": f"aucun item brut sous {C.BRONZE_DIR}"}

    st = report.statistiques(df, touches)
    dernier = pipeline.dernier_passage(pipeline.lire_journal())
    ctrl = checks.controles(df, st, dernier)
    ko = [c for c in ctrl if not c["ok"]]

    jour = pd.Timestamp(dernier["ts"]).date() if dernier else datetime.now(timezone.utc).date()
    md = report.markdown(st, ctrl, f"Rapport de qualité — {jour}", repares)
    chemin = pipeline.ecrire_sorties(df, md, jour)
    statut_alerte = alert.alerter(ko, st, jour, rapport=chemin.name)

    resume = {"ok": not ko, "entres": st["entrees"], "gardes": st["gardes"], "rejetes": st["rejetes"],
              "rejets_par_regle": {r: int(n) for r, n in st["par_regle"].items() if n},
              "controles_ko": [c["contrôle"] for c in ko], "alerte": statut_alerte, "rapport": chemin.name}
    DERNIER.clear()
    DERNIER.update({"ts": time.time(), "stats": st, "controles": ctrl})
    log(evt="qualite", **resume, duree_ms=int((time.monotonic() - t0) * 1000))
    if ko:
        log(evt="controles_faux", niveau="WARNING", controles=[f"{c['contrôle']}: {c['valeur']}" for c in ko],
            alerte=statut_alerte)
    return resume
