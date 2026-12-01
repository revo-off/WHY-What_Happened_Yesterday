"""Contrôle de chaque run, selon config/evaluation.yaml : seuils absolus puis dérive jour après jour.

MLflow ne calcule pas la dérive : le PSI est calculé ici, la règle est lue dans le YAML.
Verdict enregistré sur le run :
  recale       au moins un seuil de `controle_run` n'est pas respecté
  revue        un même indicateur dépasse son maximum plusieurs jours de suite
  valide       seuils respectés, pas de revue demandée
  indetermine  rien n'a pu être jugé (trop peu d'articles, règles illisibles)
"""
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import yaml

from . import config as C
from . import seuils

QUANTILES = np.linspace(0.1, 0.9, 9)  # 10 classes de même effectif dans la référence


def _centre(vecteurs):
    moyenne = np.asarray(vecteurs, dtype=np.float64).mean(axis=0)
    return moyenne / np.linalg.norm(moyenne)


def _parts(valeurs, bornes):
    """Part des valeurs dans chaque classe délimitée par `bornes`."""
    classes = np.searchsorted(bornes, valeurs, side="right")
    return np.bincount(classes, minlength=len(bornes) + 1) / len(valeurs)


def psi(attendu, observe, plancher=1e-4):
    """Population stability index entre deux répartitions de mêmes classes (0 = identiques)."""
    a = np.clip(np.asarray(attendu, dtype=float), plancher, None)
    o = np.clip(np.asarray(observe, dtype=float), plancher, None)
    return float(np.sum((o - a) * np.log(o / a)))


def _classes(valeurs):
    bornes = np.unique(np.quantile(valeurs, QUANTILES))
    return {"bornes": [round(float(x), 6) for x in bornes],
            "parts": [round(float(x), 6) for x in _parts(valeurs, np.round(bornes, 6))]}


def reference(df, vecteurs, mesures):
    """Ce qu'une version du modèle garde de son run : le point de comparaison de la dérive."""
    centre = _centre(vecteurs)
    return {"nb_articles": len(df), "centre": [round(float(x), 6) for x in centre],
            "similarite": _classes(np.asarray(vecteurs) @ centre),
            "longueur": _classes(df["texte"].str.len().to_numpy()),
            "sources": {s: round(float(p), 6) for s, p in df["source"].value_counts(normalize=True).items()},
            "part_bruit": mesures["part_bruit"], "coherence_moyenne": mesures["coherence_moyenne"]}


def indicateurs_derive(df, vecteurs, mesures, ref):
    """{indicateur: valeur} par rapport à la référence."""
    similarites = np.asarray(vecteurs) @ np.asarray(ref["centre"])
    longueurs = df["texte"].str.len().to_numpy()
    actuelles = df["source"].value_counts(normalize=True)
    sources = sorted(set(ref["sources"]) | set(actuelles.index))
    valeurs = {
        "psi_similarite": psi(ref["similarite"]["parts"], _parts(similarites, ref["similarite"]["bornes"])),
        "psi_sources": psi([ref["sources"].get(s, 0) for s in sources], [actuelles.get(s, 0) for s in sources]),
        "psi_longueur": psi(ref["longueur"]["parts"], _parts(longueurs, ref["longueur"]["bornes"])),
        "ecart_part_bruit": abs(mesures["part_bruit"] - ref["part_bruit"]),
        "ecart_coherence": abs(mesures["coherence_moyenne"] - ref["coherence_moyenne"]),
    }
    return {n: round(float(v), 4) for n, v in valeurs.items()}


def controler_seuils(nb_articles, mesures, regles):
    """Les critères de `controle_run`, aux bornes de la section `seuils`."""
    regle = regles["controle_run"]
    if nb_articles < regle["min_articles"]:
        return {"juge": False, "raison": f"{nb_articles} articles, il en faut au moins {regle['min_articles']}"}
    valeurs = {"part_bruit": mesures["part_bruit"],
               "part_theme_max": seuils.part_theme_max(mesures["taille_max"], nb_articles)}
    # un critère inconnu dans la configuration est une erreur, pas un critère ignoré
    criteres = seuils.juger({c: valeurs[c] for c in regle["criteres"]},
                            {c: regles["seuils"][c] for c in regle["criteres"]})
    return {"juge": True, "criteres": criteres}


def controler_derive(df, vecteurs, mesures, ref, regle, historique, fin):
    """Déclenchée si la médiane journalière d'un même indicateur dépasse son maximum pendant
    `jours_consecutifs` jours civils d'affilée, jour du run compris.

    historique : [(fenetre_fin, indicateurs)] des runs antérieurs de la même version.
    """
    if ref is None:
        return {"juge": False, "declenchee": False, "raison": "pas de version en service à laquelle se comparer"}
    if len(df) < regle["min_articles"]:
        return {"juge": False, "declenchee": False,
                "raison": f"{len(df)} articles, il en faut au moins {regle['min_articles']}"}
    du_run = indicateurs_derive(df, vecteurs, mesures, ref)
    maximums = regle["maximums"]
    inconnus = set(maximums) - set(du_run)
    if inconnus or not maximums:
        raise ValueError(f"derive.maximums vide ou indicateur inconnu : {sorted(inconnus)}")
    zone = ZoneInfo(regle["fuseau"])
    par_jour = defaultdict(list)
    for instant, valeurs in [*historique, (fin, du_run)]:
        par_jour[instant.astimezone(zone).date()].append(valeurs)
    aujourd_hui = fin.astimezone(zone).date()
    jours = [aujourd_hui - timedelta(days=k) for k in range(regle["jours_consecutifs"])]

    detail, franchis = {}, set(maximums)
    for jour in reversed(jours):
        runs = par_jour.get(jour, [])
        medianes = {n: round(float(np.median([r[n] for r in runs])), 4) for n in maximums} if runs else {}
        assez = len(runs) >= regle["min_runs_par_jour"]
        au_dessus = [n for n, maximum in maximums.items() if assez and medianes[n] > maximum]
        franchis &= set(au_dessus)
        detail[jour.isoformat()] = {"nb_runs": len(runs), "assez_de_runs": assez, "medianes": medianes,
                                    "franchis": au_dessus}
    franchis = [n for n in maximums if n in franchis]
    raison = (f"{', '.join(franchis)} au-dessus du maximum {len(jours)} jours de suite" if franchis
              else f"aucun indicateur au-dessus de son maximum {len(jours)} jours de suite")
    return {"juge": True, "declenchee": bool(franchis), "raison": raison, "indicateurs_franchis": franchis,
            "indicateurs": du_run, "maximums": maximums, "jours": detail}


def verifier(df, vecteurs, mesures, ref, historique, fin, chemin=None):
    """{"verdict", "raison", "publier", "seuils", "derive"}. Ne lève jamais : des règles illisibles donnent
    « indetermine » avec la raison, sans bloquer les thèmes."""
    try:
        regles = yaml.safe_load(Path(chemin or C.EVALUATION_FILE).read_text(encoding="utf-8"))
        absolus = controler_seuils(len(df), mesures, regles)
        derive = controler_derive(df, vecteurs, mesures, ref, regles["derive"], historique, fin)
        bloque = bool(regles["controle_run"]["recale_bloque_publication"])
    except Exception as ex:  # noqa: BLE001 - la raison est écrite sur le run
        return {"verdict": "indetermine", "raison": f"règles inutilisables : {type(ex).__name__}: {ex}",
                "publier": True}
    rates = [c for c in absolus.get("criteres", []) if c["statut"] != "ok"]
    if rates:
        verdict = "recale"
        raison = "seuils non respectés : " + ", ".join(
            f"{c['critere']} = {c['valeur']} (min {c['min']}, max {c['max']})" for c in rates)
    elif derive["declenchee"]:
        verdict, raison = "revue", derive["raison"]
    elif not absolus["juge"]:
        verdict, raison = "indetermine", absolus["raison"]
    else:
        verdict, raison = "valide", "seuils respectés, pas de revue demandée"
    return {"verdict": verdict, "raison": raison, "publier": not (verdict == "recale" and bloque),
            "seuils": absolus, "derive": derive}
