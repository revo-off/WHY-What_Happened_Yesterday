"""Porte de qualité de la CI : évalue l'échantillon versionné (eval/), relit les métriques du run MLflow et échoue
si un seuil de config/evaluation.yaml est franchi.

Un critère non mesuré (échantillon pas assez relu) est signalé comme ignoré, jamais comme réussi.
"""
from pathlib import Path

import mlflow
import pytest
import yaml
from mlflow import MlflowClient

from src import config as C
from src import embeddings, evaluation

DEPOT = Path(__file__).resolve().parents[3]
REGLES = yaml.safe_load((DEPOT / "config" / "evaluation.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def metriques(tmp_path_factory):
    dossier = DEPOT / "eval"
    if not (dossier / REGLES["echantillon"]["annotations"]).exists():
        pytest.skip("pas d'échantillon versionné dans eval/ (python -m src.evaluation preparer)")
    tmp = tmp_path_factory.mktemp("mlflow")
    cfg = C.charger(DEPOT / "config" / "clustering.yaml")
    with pytest.MonkeyPatch.context() as m:
        m.chdir(tmp)
        mlflow.set_tracking_uri(f"sqlite:///{(tmp / 'mlflow.db').as_posix()}")
        try:
            rapport = evaluation.evaluer(dossier, cfg, REGLES, embeddings.Encodeur(cfg["embedding"]["modele"]),
                                         fichier_regles=DEPOT / "config" / "evaluation.yaml")
            yield MlflowClient().get_run(rapport["run_id"]).data.metrics
        finally:
            mlflow.set_tracking_uri(None)


@pytest.mark.parametrize("critere", list(REGLES["seuils"]))
def test_seuil_respecte(metriques, critere):
    if critere not in metriques:
        pytest.skip(f"{critere} non mesuré : relire au moins {REGLES['echantillon']['relus_min']} articles")
    bornes = REGLES["seuils"][critere]
    assert bornes.get("min", float("-inf")) <= metriques[critere] <= bornes.get("max", float("inf")), \
        f"{critere} = {metriques[critere]:.3f} hors de {bornes}"
