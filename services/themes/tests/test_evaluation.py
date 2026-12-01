"""Évaluation MLflow avec seuils, contrôle de run et dérive : données jouets, sans modèle ni base Postgres."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
import pytest
import yaml
from mlflow import MlflowClient

from src import config as C
from src import controle, evaluation, seuils

DEPOT = Path(__file__).resolve().parents[3]
CFG = {"fenetre_heures": 24, "embedding": {"modele": "jouet"},
       "regroupement": {"algorithme": "hdbscan", "min_cluster_size": 3, "min_samples": 2,
                        "cluster_selection_method": "leaf"},
       "nommage": {"mots_cles": 8, "mots_nom": 3}}
REGLES = {"echantillon": {"fenetre": "fenetre.parquet", "annotations": "echantillon.csv", "relus_min": 20},
          "seuils": {"precision_paires": {"min": 0.85}, "rappel_paires": {"min": 0.6}, "stabilite": {"min": 0.7},
                     "part_bruit": {"max": 0.6}, "part_theme_max": {"max": 0.5}},
          "stabilite": {"tirages": 3, "part_gardee": 0.9}}


class Jouet:
    """Trois sujets bien séparés : le premier mot du texte donne la direction du vecteur."""

    cle = "jouet rev=1"
    SUJETS = ["carburants", "rugby", "espace"]

    def encoder(self, textes):
        hasard = np.random.default_rng(0)
        X = hasard.normal(0, 0.01, (len(textes), 3))
        for k, t in enumerate(textes):
            X[k, self.SUJETS.index(t.split()[0])] += 1
        return X.astype(np.float32)


def fenetre(par_sujet=10):
    return pd.DataFrame([{"id": f"{s}{n:02}", "source": "s", "lien": "https://s.fr", "titre": f"{s} article {n}",
                          "extrait": None, "publie_le": pd.Timestamp("2026-11-30T08:00:00Z")}
                         for s in Jouet.SUJETS for n in range(par_sujet)])


# --- seuils et mesures ------------------------------------------------------------------------
def test_precision_et_rappel_par_paires():
    assert evaluation.paires(["a", "a", "b", "b"], [0, 0, 1, 1]) == (1.0, 1.0)
    assert evaluation.paires(["a", "a", "b", "b"], [0, 0, 0, 0]) == (pytest.approx(1 / 3), 1.0)  # tout mélangé
    assert evaluation.paires(["a", "a", "a", "a"], [0, 0, 1, 1]) == (1.0, pytest.approx(1 / 3))  # événement coupé
    # deux « isole » ne sont pas le même événement, deux articles en bruit ne sont pas groupés
    assert evaluation.paires(["isolé", "isole", "a", "a"], [0, 0, -1, -1]) == (0.0, 0.0)
    assert evaluation.paires(["isole", "isole"], [-1, -1]) == (None, None)


def test_seuils_juges_par_mlflow():
    regles = {"a": {"min": 0.5}, "b": {"min": 0.2, "max": 0.4}}

    def juger(**mesures):
        criteres = seuils.juger(mesures, regles)
        return seuils.verdict(criteres), [c["statut"] for c in criteres]

    assert juger(a=0.5, b=0.4) == ("reussi", ["ok", "ok"])  # bornes incluses
    assert juger(a=0.49, b=0.3) == ("echec", ["ko", "ok"])
    assert juger(a=0.9, b=0.41) == ("echec", ["ok", "ko"])
    assert juger(a=0.9, b=0.19) == ("echec", ["ok", "ko"])
    assert juger(a=float("nan"), b=0.3) == ("incomplet", ["non_mesure", "ok"])
    assert juger(b=0.9)[0] == "echec"  # un seuil franchi l'emporte sur une mesure absente


def test_choix_de_l_echantillon():
    labels = np.array([0] * 5 + [1] * 5 + [2] * 5 + [-1] * 45)
    vecteurs = np.random.default_rng(1).normal(size=(60, 4))
    choix = evaluation.choisir(labels, vecteurs, 24)
    assert len(choix) == 24 and {"theme", "voisin", "bruit"} <= set(choix.values())
    pris = {int(labels[i]) for i, raison in choix.items() if raison == "theme"}
    assert all(i in choix for i in np.flatnonzero(np.isin(labels, list(pris))))  # les thèmes sont pris entiers
    assert choix == evaluation.choisir(labels, vecteurs, 24)  # même tirage à chaque fois


def _relire(chemin, evenement, relecteur="AB"):
    df = pd.read_csv(chemin, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df["evenement"] = [evenement(i) for i in df["article_id"]]
    df["relecteur"], df["relu_le"] = relecteur, "2026-12-01"
    df.to_csv(chemin, sep=";", index=False, encoding="utf-8-sig")


@pytest.fixture
def dossier(tmp_path, monkeypatch, suivi_mlflow):
    fenetre().to_parquet(tmp_path / "entree.parquet", index=False)
    (tmp_path / "evaluation.yaml").write_text(yaml.safe_dump(REGLES), encoding="utf-8")
    monkeypatch.setattr(C, "EVALUATION_FILE", str(tmp_path / "evaluation.yaml"))
    assert evaluation.preparer(tmp_path / "entree.parquet", tmp_path / "eval", CFG, REGLES, Jouet(), taille=30) == (30, 30)
    return tmp_path / "eval"


def test_evaluation_et_echantillon_relu_attaches_au_run(dossier):
    def evaluer():
        rapport = evaluation.evaluer(dossier, CFG, REGLES, Jouet())
        return rapport, MlflowClient().get_run(rapport["run_id"]).data

    # sortie du modèle non relue : jamais comptée comme une vérité
    rapport, run = evaluer()
    assert rapport["verdict"] == "incomplet" and "precision_paires" not in run.metrics
    _relire(dossier / "echantillon.csv", lambda i: i[:-2], relecteur="")  # sans nom de relecteur : pas relu
    assert evaluer()[0]["echantillon"]["nb_relus"] == 0

    _relire(dossier / "echantillon.csv", lambda i: i[:-2])  # l'identifiant jouet commence par le sujet
    rapport, run = evaluer()
    assert run.metrics["precision_paires"] == 1.0 and run.tags["relecteurs"] == "AB"
    assert run.tags["verdict"] == rapport["verdict"]
    fichiers = {a.path for a in MlflowClient().list_artifacts(rapport["run_id"])}
    assert {"echantillon_relu.json", "echantillon.csv", "fenetre.parquet", "evaluation.yaml", "rapport.json"} <= fichiers
    table = mlflow.load_table("echantillon_relu.json", run_ids=[rapport["run_id"]])
    assert {"titre", "prediction", "evenement", "relecteur"} <= set(table.columns) and len(table) == 30

    _relire(dossier / "echantillon.csv", lambda i: "un seul et même événement")  # le rappel s'effondre
    rapport, _ = evaluer()
    assert rapport["verdict"] == "echec"
    assert {c["critere"]: c["statut"] for c in rapport["criteres"]}["rappel_paires"] == "ko"


def test_commande_evaluer_code_de_sortie(dossier, monkeypatch):
    monkeypatch.setattr(C, "EVAL_DIR", str(dossier))
    monkeypatch.setattr(C, "charger", lambda path=None: CFG)
    monkeypatch.setattr(evaluation.embeddings, "Encodeur", lambda modele: Jouet())
    with pytest.raises(FileExistsError):  # la relecture n'est pas écrasée par accident
        evaluation.main(["preparer", "--entree", str(dossier.parent / "entree.parquet")])
    assert evaluation.main(["evaluer"]) == 2
    _relire(dossier / "echantillon.csv", lambda i: "tout pareil")
    assert evaluation.main(["evaluer"]) == 1
    assert evaluation.main(["evaluer", "--version", "champion"]) == 1  # aucun champion


# --- contrôle de run --------------------------------------------------------------------------
REGLES_RUN = {
    "seuils": {"part_bruit": {"min": 0.35, "max": 0.6}, "part_theme_max": {"max": 0.2}},
    "controle_run": {"min_articles": 10, "criteres": ["part_bruit", "part_theme_max"],
                     "recale_bloque_publication": True},
    "derive": {"jours_consecutifs": 2, "min_runs_par_jour": 3, "min_articles": 10, "fuseau": "Europe/Paris",
               "maximums": {"psi_similarite": 0.25, "psi_sources": 0.25, "psi_longueur": 0.25,
                            "ecart_part_bruit": 0.1, "ecart_coherence": 0.1}}}
HASARD = np.random.default_rng(0)
VECTEURS = HASARD.normal([3, 0, 0], 0.3, (100, 3))
VECTEURS /= np.linalg.norm(VECTEURS, axis=1, keepdims=True)
ARTICLES = pd.DataFrame({"source": [f"s{k % 4}" for k in range(100)],
                         "texte": ["x" * int(n) for n in HASARD.integers(20, 200, 100)]})
MESURES = {"part_bruit": 0.5, "coherence_moyenne": 0.8, "taille_max": 10}
REFERENCE = controle.reference(ARTICLES, VECTEURS, MESURES)
FIN = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
ECART = {"coherence_moyenne": 0.6}  # écart de 0,2 pour un maximum de 0,1


@pytest.fixture
def chemin(tmp_path):
    fichier = tmp_path / "evaluation.yaml"
    fichier.write_text(yaml.safe_dump(REGLES_RUN), encoding="utf-8")
    return fichier


def passe(jours_avant, nombre, df=ARTICLES, vecteurs=VECTEURS, **mesures):
    """`nombre` runs antérieurs, `jours_avant` jours avant FIN."""
    valeurs = controle.indicateurs_derive(df, vecteurs, {**MESURES, **mesures}, REFERENCE)
    return [(FIN - timedelta(days=jours_avant, minutes=30 * (k + 1)), valeurs) for k in range(nombre)]


def verifier(chemin, historique=(), df=ARTICLES, vecteurs=VECTEURS, ref=REFERENCE, **mesures):
    return controle.verifier(df, vecteurs, {**MESURES, **mesures}, ref, list(historique), FIN, chemin)


def test_psi():
    assert controle.psi([0.5, 0.5], [0.5, 0.5]) == 0
    assert controle.psi([0.5, 0.5], [0.9, 0.1]) == pytest.approx(0.4 * np.log(1.8) - 0.4 * np.log(0.2))
    assert controle.psi([1.0, 0.0], [0.0, 1.0]) > 10  # classe jamais vue : grand, mais fini


def test_verdict_valide_sur_la_reference_elle_meme(chemin):
    res = verifier(chemin)
    assert (res["verdict"], res["publier"], res["derive"]["declenchee"]) == ("valide", True, False)
    assert all(v < 0.01 for v in res["derive"]["indicateurs"].values()), res["derive"]["indicateurs"]


@pytest.mark.parametrize("mesures, critere", [({"part_bruit": 0.7}, "part_bruit"),
                                              ({"part_bruit": 0.1}, "part_bruit"),
                                              ({"taille_max": 25}, "part_theme_max")])
def test_verdict_recale(chemin, mesures, critere):
    res = verifier(chemin, **mesures)
    assert (res["verdict"], res["publier"]) == ("recale", False) and critere in res["raison"]


@pytest.mark.parametrize("changement, indicateur", [
    ({"coherence_moyenne": 0.6}, "ecart_coherence"),
    ({"df": ARTICLES.assign(source="s0")}, "psi_sources"),
    ({"df": ARTICLES.assign(texte="court")}, "psi_longueur"),
    ({"vecteurs": np.tile([0.0, 1.0, 0.0], (100, 1))}, "psi_similarite"),
])
def test_revue_quand_le_seuil_est_franchi_deux_jours_de_suite(chemin, changement, indicateur):
    historique = passe(1, 3, **changement) + passe(0, 2, **changement)
    res = verifier(chemin, historique, **changement)
    assert (res["verdict"], res["publier"]) == ("revue", True), res
    assert res["derive"]["indicateurs_franchis"] == [indicateur] and indicateur in res["raison"]


@pytest.mark.parametrize("historique", [
    passe(0, 20, **ECART),                                   # un seul jour, même très écarté
    passe(1, 3) + passe(0, 2, **ECART),                      # la veille était normale
    passe(2, 3, **ECART) + passe(0, 2, **ECART),             # jours non consécutifs
    passe(1, 2, **ECART) + passe(0, 2, **ECART),             # veille avec trop peu de runs
    passe(1, 3, **ECART),                                    # jour du run avec trop peu de runs
    passe(1, 3, part_bruit=0.38) + passe(0, 2, **ECART),     # deux indicateurs différents
])
def test_pas_de_revue_sans_le_meme_seuil_deux_jours_de_suite(chemin, historique):
    assert verifier(chemin, historique, **ECART)["verdict"] == "valide"


def test_les_jours_se_comptent_a_l_heure_de_paris(chemin):
    valeurs = passe(0, 1, **ECART)[0][1]
    la_veille = [(datetime(2026, 12, 1, 22, 30 + k, tzinfo=timezone.utc), valeurs) for k in range(3)]  # 23 h 30
    assert verifier(chemin, la_veille + passe(0, 2, **ECART), **ECART)["verdict"] == "revue"
    le_jour = [(datetime(2026, 12, 1, 23, 30 + k, tzinfo=timezone.utc), valeurs) for k in range(3)]    # 00 h 30
    assert verifier(chemin, le_jour + passe(0, 2, **ECART), **ECART)["verdict"] == "valide"


def test_recale_l_emporte_sur_revue(chemin):
    res = verifier(chemin, passe(1, 3, **ECART) + passe(0, 2, **ECART), part_bruit=0.9, **ECART)
    assert res["verdict"] == "recale" and res["derive"]["declenchee"]  # la dérive reste dans le détail


def test_indetermine_et_reference_absente(chemin, tmp_path):
    petit = verifier(chemin, df=ARTICLES[:5], vecteurs=VECTEURS[:5])
    assert petit["verdict"] == "indetermine" and "au moins 10" in petit["raison"] and petit["publier"]
    sans = verifier(chemin, ref=None)
    assert sans["verdict"] == "valide" and not sans["derive"]["juge"]
    absent = verifier(tmp_path / "absent.yaml")
    assert absent["verdict"] == "indetermine" and "FileNotFoundError" in absent["raison"] and absent["publier"]


def test_configuration_du_depot_coherente():
    """config/evaluation.yaml est complet et ses règles s'appliquent."""
    fichier = DEPOT / "config" / "evaluation.yaml"
    regles = yaml.safe_load(fichier.read_text(encoding="utf-8"))
    assert set(regles["seuils"]) == {"precision_paires", "rappel_paires", "stabilite", "part_bruit", "part_theme_max"}
    n = regles["derive"]["min_articles"]
    df = pd.concat([ARTICLES] * (n // 100 + 1), ignore_index=True)
    vecteurs = np.tile(VECTEURS, (n // 100 + 1, 1))
    res = controle.verifier(df, vecteurs, MESURES, controle.reference(df, vecteurs, MESURES), [], FIN, fichier)
    assert res["verdict"] == "valide" and res["derive"]["juge"] and res["seuils"]["juge"], res
    assert set(regles["derive"]["maximums"]) == set(res["derive"]["indicateurs"])
    assert regles["derive"]["jours_consecutifs"] >= 2
    json.dumps(res)  # enregistrable tel quel sur le run
