"""Des vecteurs aux thèmes habillés et mesurés : le même calcul pour un run et pour l'évaluation."""
from . import cluster, naming, titres
from . import config as C


def analyser(df, vecteurs, cfg, labels=None):
    """{"labels", "noms", "fiches", "mesures"} pour des articles `df` alignés sur `vecteurs`.
    labels : thèmes prédits par le modèle du registre ; calculés avec `cfg` s'ils ne sont pas donnés."""
    if labels is None:
        labels = cluster.regrouper(vecteurs, cfg["regroupement"])
    mesures = cluster.metriques(vecteurs, labels)
    noms = naming.nommer(list(df["texte"]), labels, cfg["nommage"]["mots_cles"], cfg["nommage"]["mots_nom"])
    fiches = titres.habiller(df, labels, vecteurs, noms, C.noms_sources(), cfg["nommage"])
    mesures.update(themes_mixtes=sum(f["mixte"] for f in fiches.values()),
                   coherence_moyenne=round(sum(f["coherence"] for f in fiches.values()) / max(len(fiches), 1), 3))
    return {"labels": labels, "noms": noms, "fiches": fiches, "mesures": mesures}
