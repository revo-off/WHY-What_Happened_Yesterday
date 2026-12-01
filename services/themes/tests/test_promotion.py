"""Circuit de promotion et retour arrière, sur un MLflow jetable (sans serveur ni Postgres).

Le retour arrière est testé ici : après promotion puis retour, models:/why_themes@champion charge la version N-1.
"""
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
import pytest
import yaml
from mlflow import MlflowClient

from src import config as C
from src import evaluation, promotion, registre, suivi
from tests.test_evaluation import CFG, REGLES, Jouet, fenetre

DEPOT = Path(__file__).resolve().parents[3]
URI = f"models:/{C.MODELE_NOM}@champion"
VECTEURS = Jouet().encoder([f"{s} x" for s in Jouet.SUJETS for _ in range(10)])


def parametres(taille_min):
    return {**CFG, "regroupement": {**CFG["regroupement"], "min_cluster_size": taille_min}}


def inscrire(cfg, verdict="valide"):
    """Enregistre une version comme le fait un run du pipeline."""
    mlflow.set_experiment(suivi.EXPERIENCE)
    with mlflow.start_run():
        mlflow.log_params(suivi.aplatir(cfg))
        return registre.enregistrer({"parametres": cfg, "modele": Jouet.cle, "reference": {}}, {"verdict": verdict})


def en_service():
    """Ce que charge le pipeline : (paramètres, prédictions) du modèle désigné par l'alias champion."""
    modele = mlflow.pyfunc.load_model(URI)
    predits = modele.predict(pd.DataFrame({"vecteur": list(VECTEURS)}))["theme"].to_numpy()
    return modele.unwrap_python_model().contenu["parametres"], predits


def alias(nom):
    return str(MlflowClient().get_model_version_by_alias(C.MODELE_NOM, nom).version)


def test_retour_arriere_charge_la_version_precedente(suivi_mlflow):
    versions = {inscrire(parametres(t)): t for t in (3, 4, 11)}  # 11 : aucun groupe de 10 ne suffit
    un, deux, trois = versions
    resultats = {}
    for numero in versions:
        registre.promouvoir(numero, "Alice")
        resultats[numero] = en_service()
        assert alias("champion") == numero and resultats[numero][0] == parametres(versions[numero])
    assert not np.array_equal(resultats[deux][1], resultats[trois][1])  # les deux versions se distinguent

    assert registre.retour("Bob") == deux  # N-1, pas la première

    cfg, predits = en_service()
    assert alias("champion") == deux and alias("precedent") == trois
    assert cfg == parametres(4) and np.array_equal(predits, resultats[deux][1])
    assert MlflowClient().get_model_version(C.MODELE_NOM, deux).tags["par_qui"] == "Bob"


def test_retour_en_ligne_de_commande(suivi_mlflow):
    assert registre.main(["retour", "--par", "Bob"]) == 1  # rien à remettre
    un, deux = inscrire(parametres(3)), inscrire(parametres(4))
    registre.promouvoir(un, "Alice")
    assert registre.main(["retour", "--par", "Bob"]) == 1  # une seule version a été en service
    registre.promouvoir(deux, "Alice")
    assert registre.main(["retour", "--par", "Bob"]) == 0 and alias("champion") == un


@pytest.fixture
def dossier(tmp_path, monkeypatch, suivi_mlflow):
    regles = {**REGLES, "seuils": {"precision_paires": {"min": 0.85}, "part_theme_max": {"max": 0.5}}}
    fenetre().to_parquet(tmp_path / "entree.parquet", index=False)
    (tmp_path / "evaluation.yaml").write_text(yaml.safe_dump(regles), encoding="utf-8")
    monkeypatch.setattr(C, "EVALUATION_FILE", str(tmp_path / "evaluation.yaml"))
    monkeypatch.setattr(C, "EVAL_DIR", str(tmp_path / "eval"))
    monkeypatch.setattr(promotion.embeddings, "Encodeur", lambda modele: Jouet())
    evaluation.preparer(tmp_path / "entree.parquet", tmp_path / "eval", CFG, regles, Jouet(), taille=30)
    return tmp_path / "eval"


def relire(dossier, evenement):
    chemin = dossier / "echantillon.csv"
    df = pd.read_csv(chemin, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df["evenement"], df["relecteur"] = [evenement(i) for i in df["article_id"]], "AB"
    df.to_csv(chemin, sep=";", index=False, encoding="utf-8-sig")


def test_la_ci_ne_promeut_que_si_les_seuils_passent(dossier):
    ancien, candidate = inscrire(parametres(3)), inscrire(parametres(3))
    registre.promouvoir(ancien, "Alice")
    MlflowClient().set_registered_model_alias(C.MODELE_NOM, "candidat", candidate)

    def refusee(attendu):
        assert promotion.main(["candidat", "--par", "ci:test"]) == 1
        assert alias("champion") == ancien
        assert MlflowClient().get_model_version(C.MODELE_NOM, candidate).tags["evaluation"] == attendu

    refusee("incomplet")  # échantillon non relu
    relire(dossier, lambda i: "isole")  # le relecteur contredit tous les groupes
    refusee("echec")

    relire(dossier, lambda i: i[:-2])
    assert promotion.main(["candidat", "--par", "ci:test"]) == 0
    assert alias("champion") == candidate and alias("precedent") == ancien
    assert registre.version_de("candidat") is None


def test_la_ci_refuse_une_version_au_run_non_valide(dossier):
    relire(dossier, lambda i: i[:-2])
    mauvaise = inscrire(parametres(3), verdict="recale")
    assert promotion.main([mauvaise, "--par", "ci:test"]) == 1 and registre.version_de("champion") is None
    assert promotion.main(["precedent", "--par", "ci:test"]) == 1  # alias que rien ne porte


def test_la_ci_refuse_d_autres_embeddings(dossier, monkeypatch):
    version = inscrire(parametres(3))
    autre = Jouet()
    autre.cle = "autres poids"
    monkeypatch.setattr(promotion.embeddings, "Encodeur", lambda modele: autre)
    assert promotion.main([version, "--par", "ci:test"]) == 1 and registre.version_de("champion") is None


def test_fiche_modele_recopiee_dans_le_registre(suivi_mlflow):
    fiche = DEPOT / "docs" / "fiche-modele.md"
    version = inscrire(parametres(3))
    registre.promouvoir(version, "Alice")
    assert registre.main(["decrire", "champion", "--fiche", str(fiche)]) == 0
    v = MlflowClient().get_model_version(C.MODELE_NOM, version)
    assert v.description == fiche.read_text(encoding="utf-8")
    assert "fiche-modele.md" in {a.path for a in MlflowClient().list_artifacts(v.run_id)}
