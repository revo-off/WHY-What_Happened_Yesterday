"""Contrôles de données : des faits vérifiés sur les vraies données (pas du test de code).

Assertions maison plutôt qu'un outil dédié (Great Expectations, Soda...) : 9 faits simples, aucune dépendance
de plus, et chaque contrôle renvoie une valeur chiffrée qu'on publie telle quelle en métrique et dans le mail.
"""
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config as C


def sources_configurees(path=None):
    """Identifiants des sources de config/sources.yml qui ont une URL. Vide si le fichier est illisible."""
    try:
        import yaml

        feeds = yaml.safe_load(Path(path or C.FEEDS_FILE).read_text(encoding="utf-8"))["feeds"]
        return {f["id"] for f in feeds if f.get("url")}
    except Exception:  # noqa: BLE001 - un fichier de config absent ne doit pas faire planter le contrôle
        return set()


def sources_sans_date(path=None):
    """Sources dont le flux ne fournit aucune date (`sans_date: true`) : R07 les rejette, on ne les juge pas sur ce critère."""
    try:
        import yaml

        feeds = yaml.safe_load(Path(path or C.FEEDS_FILE).read_text(encoding="utf-8"))["feeds"]
        return {f["id"] for f in feeds if f.get("sans_date")}
    except Exception:  # noqa: BLE001
        return set()


def controle(nom, valeur, seuil, ok, detail=""):
    return {"contrôle": nom, "valeur": valeur, "seuil": seuil, "ok": bool(ok), "détail": detail}


def controles(df, stats, dernier, configurees=None, maintenant=None):
    """Liste de contrôles. `dernier` = dernier événement `run` du collecteur (dict) ou None."""
    maintenant = maintenant or datetime.now(timezone.utc)
    propres = df[df["regle"].isna()]
    par_source = stats["par_source"]

    n_futur = int((propres["publie_utc"] > propres["recupere_utc"] + C.TOLERANCE_FUTUR).sum())
    n_vides = int((propres["titre"].fillna("").str.len() < C.TITRE_MIN).sum())
    n_dup = int(propres.duplicated(["source", "lien"]).sum())
    n_liens = int((~propres["lien"].fillna("").str.match(r"https?://")).sum())
    n_long = int((propres["resume"].fillna("").str.len() > C.EXTRAIT_MAX).sum())
    sans_date = sources_sans_date()
    jugees = par_source[~par_source.index.isin(sans_date)]
    trop_rejetees = jugees.index[jugees["taux_rejet"] > C.TAUX_REJET_MAX].tolist()
    configurees = configurees if configurees is not None else (sources_configurees() or set(df["source"]))
    muettes = sorted(configurees - sans_date - set(propres["source"]))
    taux_max = jugees["taux_rejet"].max() if len(jugees) else 0.0

    res = [
        controle("Aucune date future", n_futur, 0, n_futur == 0),
        controle("Aucun titre vide", n_vides, 0, n_vides == 0),
        controle("Aucun doublon (source, lien)", n_dup, 0, n_dup == 0),
        controle("Tous les liens sont http(s)", n_liens, 0, n_liens == 0),
        controle(f"Extraits <= {C.EXTRAIT_MAX} caractères", n_long, 0, n_long == 0),
        controle("Taux de rejet max par source", f"{taux_max:.0%}", f"<= {C.TAUX_REJET_MAX:.0%}",
                 not trop_rejetees, ", ".join(trop_rejetees)),
        controle("Aucune source muette (0 item gardé)", len(muettes), 0, not muettes, ", ".join(muettes)),
    ]
    if dernier is None:
        res.append(controle("La collecte a tourné", "aucun passage", ">= 1", False, "journal de collecte vide ou absent"))
    else:
        ts = pd.Timestamp(dernier["ts"])
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
        age = maintenant - ts.to_pydatetime()
        echecs = int(dernier.get("echecs", 0))
        res.append(controle("Aucune source en échec au dernier passage", echecs, 0, echecs == 0))
        res.append(controle("Fraîcheur : âge du dernier passage", f"{age.total_seconds() / 3600:.1f} h",
                            f"<= {C.FRAICHEUR_MAX.total_seconds() / 3600:.0f} h", age <= C.FRAICHEUR_MAX,
                            f"dernier passage : {dernier['ts']}"))
    return res
