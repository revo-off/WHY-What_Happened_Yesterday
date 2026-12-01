"""Trace MLflow de chaque run du pipeline : paramètres, métriques, dérive, verdict et règle appliquée."""
from pathlib import Path

import mlflow
from mlflow import MlflowClient

from . import config as C
from . import registre

EXPERIENCE = "why_themes_runs"
DRIFT = {True: "ALERTE", False: "OK"}


def aplatir(valeurs, prefixe=""):
    """{"regroupement": {"min_samples": 2}} -> {"regroupement.min_samples": 2}"""
    plat = {}
    for cle, v in valeurs.items():
        if isinstance(v, dict):
            plat.update(aplatir(v, f"{prefixe}{cle}."))
        else:
            plat[f"{prefixe}{cle}"] = v
    return plat


def tracer(run_id, parametres, modele, mesures, bilan, version, candidat, publie, inscription=None):
    """Crée le run MLflow. Avec `inscription` (contenu d'une version), l'enregistre dans le Model Registry.

    Renvoie (identifiant du run MLflow, numéro de la nouvelle version ou None).
    """
    mlflow.set_experiment(EXPERIENCE)
    derive = bilan.get("derive", {})
    nouvelle = None
    with mlflow.start_run(run_name=run_id) as run:
        mlflow.log_params({**aplatir(parametres), "modele_embeddings": modele})
        metriques = {k: float(v) for k, v in mesures.items() if isinstance(v, (int, float))}
        if derive.get("juge"):
            indicateurs = derive["indicateurs"]
            metriques.update({f"drift_{k}": v for k, v in indicateurs.items()})
            metriques["drift_psi"] = max(v for k, v in indicateurs.items() if k.startswith("psi_"))
        mlflow.log_metrics(metriques)
        mlflow.set_tags({"pg_run_id": run_id, "verdict": bilan["verdict"], "raison": bilan["raison"],
                         "drift_verdict": DRIFT[derive["declenchee"]] if derive.get("juge") else "NON_JUGE",
                         "candidat": candidat, "publie": publie, "version_modele": version or ""})
        if Path(C.EVALUATION_FILE).exists():
            mlflow.log_artifact(C.EVALUATION_FILE)
        mlflow.log_dict(bilan, "controle.json")
        if inscription:
            nouvelle = registre.enregistrer(inscription, {"verdict": bilan["verdict"], "pg_run_id": run_id})
            mlflow.set_tag("version_modele", nouvelle)
            if candidat:
                MlflowClient().set_registered_model_alias(C.MODELE_NOM, "candidat", nouvelle)
    return run.info.run_id, nouvelle
