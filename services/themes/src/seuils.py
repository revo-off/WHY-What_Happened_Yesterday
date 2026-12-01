"""Comparaison aux seuils, faite par MLflow (MetricThreshold + validate_evaluation_results)."""
import logging
import math

import mlflow
from mlflow.models import EvaluationResult, MetricThreshold
from mlflow.models.evaluation.validation import ModelValidationFailedException

logging.getLogger("mlflow.models.evaluation.validation").setLevel(logging.WARNING)


def part_theme_max(taille_max, nb_articles):
    """Part des articles dans le plus gros thème."""
    return round(taille_max / nb_articles, 4) if nb_articles else 0.0


def _passe(critere, valeur, borne, plus_grand_est_mieux):
    try:
        mlflow.validate_evaluation_results(
            {critere: MetricThreshold(threshold=borne, greater_is_better=plus_grand_est_mieux)},
            EvaluationResult(metrics={critere: valeur}, artifacts={}))
    except ModelValidationFailedException:
        return False
    return True


def juger(mesures, seuils):
    """[{critere, valeur, min, max, statut}] avec statut ok | ko | non_mesure. Bornes incluses."""
    lignes = []
    for critere, bornes in seuils.items():
        valeur = mesures.get(critere)
        if valeur is None or math.isnan(valeur):
            statut, valeur = "non_mesure", None
        else:
            valeur = round(float(valeur), 4)
            ok = all(_passe(critere, valeur, bornes[nom], sens) for nom, sens in (("min", True), ("max", False))
                     if nom in bornes)
            statut = "ok" if ok else "ko"
        lignes.append({"critere": critere, "valeur": valeur, "min": bornes.get("min"), "max": bornes.get("max"),
                       "statut": statut})
    return lignes


def verdict(criteres):
    statuts = {c["statut"] for c in criteres}
    return "echec" if "ko" in statuts else "incomplet" if "non_mesure" in statuts else "reussi"
