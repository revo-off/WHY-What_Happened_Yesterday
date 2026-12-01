"""Embeddings et cache sur dix articles (vrai modèle), regroupement, nommage, et run complet tracé en base.

Le modèle est téléchargé au premier passage (~220 Mo). Les tests de base de données demandent TEST_DATABASE_URL.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from mlflow import MlflowClient

from src import cluster, data, embeddings, job, naming, registre, store
from src import config as C

FIN = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
MODELE = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
TITRES = [
    "Carburants : le prix de l'essence repart à la hausse",
    "Le prix du gazole et de l'essence augmente dans les stations",
    "Carburants : où trouver l'essence la moins chère",
    "Hausse des carburants : le prix à la pompe inquiète les automobilistes",
    "Rugby : le XV de France bat l'Afrique du Sud",
    "XV de France : les Bleus renversent les Springboks au rugby",
    "Rugby : après la victoire du XV de France, les notes des Bleus",
    "France-Afrique du Sud : un match de rugby historique pour les Bleus",
    "Une nouvelle recette de soupe au potiron",
    "La NASA cherche à prolonger la vie du télescope Hubble",
]
CFG = {"fenetre_heures": 24, "embedding": {"modele": MODELE},
       "regroupement": {"algorithme": "hdbscan", "min_cluster_size": 3, "min_samples": 2,
                        "cluster_selection_method": "leaf"},
       "nommage": {"mots_cles": 8, "mots_nom": 3}}


def articles(titres=TITRES, publie="2026-11-30T08:00:00Z"):
    return pd.DataFrame([{"id": f"a{n:02}", "source": "s", "lien": f"https://s.fr/{n}", "titre": t, "extrait": None,
                          "publie_le": pd.Timestamp(publie), "brut_path": "x"} for n, t in enumerate(titres)])


class CacheMemoire:
    def __init__(self):
        self.d = {}

    def lire(self, cle, ids):
        return {(i, h): v for (c, i, h), v in self.d.items() if c == cle and i in ids}

    def ecrire(self, cle, lignes):
        self.d.update({(cle, i, h): v for i, h, v in lignes})


@pytest.fixture(scope="module")
def encodeur():
    return embeddings.Encodeur(MODELE)


@pytest.fixture
def silver(tmp_path, monkeypatch, suivi_mlflow):
    articles().to_parquet(tmp_path / "articles_propres.parquet", index=False)
    monkeypatch.setattr(C, "SILVER_DIR", str(tmp_path))
    monkeypatch.setattr(C, "GOLD_DIR", str(tmp_path / "gold"))
    monkeypatch.setattr(C, "LOG_FILE", str(tmp_path / "themes.jsonl"))
    monkeypatch.setattr(C, "QUALITY_LOG", str(tmp_path / "qualite.jsonl"))
    monkeypatch.setattr(C, "charger", lambda path=None: CFG)
    monkeypatch.setattr(C, "EVALUATION_FILE", str(tmp_path / "evaluation.yaml"))  # absent sauf si le test l'écrit
    return tmp_path


def test_fenetre_et_empreinte(tmp_path):
    df = articles(TITRES[:3])
    df.loc[0, "publie_le"] = pd.Timestamp("2026-11-29T11:00:00Z")  # trop vieux
    df.loc[1, "publie_le"] = pd.Timestamp("2026-11-30T13:00:00Z")  # après la fin
    df.to_parquet(tmp_path / "articles_propres.parquet", index=False)
    fenetre, debut = data.charger_fenetre(tmp_path, FIN, 24)
    assert list(fenetre["id"]) == ["a02"] and debut == datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    autre = fenetre.assign(texte="autre texte")
    assert data.empreinte(fenetre) == data.empreinte(fenetre.copy()) != data.empreinte(autre)


def test_embeddings_dix_articles_et_cache(encodeur):
    df = articles().assign(texte=TITRES)
    cache = CacheMemoire()
    v1, calcules = embeddings.vectoriser(df, encodeur, cache)
    assert v1.shape == (10, 384) and calcules == 10
    np.testing.assert_allclose(np.linalg.norm(v1, axis=1), 1, atol=1e-5)
    assert v1[0] @ v1[1] > v1[0] @ v1[4]  # deux articles carburants plus proches qu'un carburant et un rugby

    v2, calcules = embeddings.vectoriser(df, encodeur, cache)
    assert calcules == 0
    np.testing.assert_allclose(v1, v2, atol=1e-6)

    df.loc[0, "texte"] = "Texte corrigé"
    assert embeddings.vectoriser(df, encodeur, cache)[1] == 1  # seul l'article modifié est recalculé


def test_metriques():
    X = np.array([[1, 0], [1, 0], [0, 1], [0, 1], [1, 0]], dtype=float)
    m = cluster.metriques(X, [0, 0, 1, 1, -1])
    assert (m["nb_themes"], m["taille_mediane"], m["part_bruit"], m["silhouette"]) == (2, 2.0, 0.2, 1.0)
    assert cluster.metriques(X, [-1] * 5)["silhouette"] is None


def test_nommage_mots_discriminants():
    noms = naming.nommer(TITRES[:8], [0] * 4 + [1] * 4)
    assert "carburants" in noms[0]["mots_cles"] and "rugby" in noms[1]["mots_cles"]
    assert not {"le", "de", "la"} & set(noms[0]["mots_cles"] + noms[1]["mots_cles"])


def test_derniere_qualite(tmp_path):
    journal = tmp_path / "q.jsonl"
    assert job.derniere_qualite(journal) == {"ok": None}
    journal.write_text('{"evt": "qualite", "ok": false, "controles_ko": ["x"]}\n{"evt": "demarrage"}\n', encoding="utf-8")
    assert job.derniere_qualite(journal)["controles_ko"] == ["x"]


# --- avec Postgres -----------------------------------------------------------------------------
@pytest.fixture
def conn():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL non défini")
    with store.connect(url) as c:
        c.execute("DROP VIEW IF EXISTS themes_courants")
        c.execute("DROP TABLE IF EXISTS articles_themes, themes, runs, embeddings")
        yield c


def test_run_complet_trace(conn, silver, encodeur):
    un = job.executer(FIN, conn, encodeur)
    assert un["ok"], un
    assert un["nb_themes"] >= 2 and un["embeddings_calcules"] == 10

    statut, nb, h, version, parametres, metriques, artefacts = conn.execute(
        "SELECT statut, nb_articles, hash_entree, modele_version, parametres, metriques, artefacts "
        "FROM runs WHERE run_id = %s", (un["run_id"],)).fetchone()
    assert (statut, nb, parametres) == ("succes", 10, CFG) and len(h) == 64 and "fastembed" in version
    assert metriques["nb_themes"] == un["nb_themes"]
    assert set(artefacts) == {"entree.parquet", "affectations.parquet", "themes.json", "run.json"}
    assert conn.execute("SELECT sum(taille) FROM themes WHERE run_id = %s", (un["run_id"],)).fetchone()[0] == \
        conn.execute("SELECT count(*) FROM articles_themes WHERE run_id = %s", (un["run_id"],)).fetchone()[0]

    # titre et description : en base, dans themes.json, et la cohérence est suivie dans les métriques du run
    lignes = conn.execute("SELECT titre, description, titre_methode, coherence, mixte FROM themes "
                          "WHERE run_id = %s", (un["run_id"],)).fetchall()
    assert len(lignes) == un["nb_themes"]
    for titre, description, methode, coherence, mixte in lignes:
        assert titre and len(titre) <= 70 and methode in ("groupe", "repli") and 0 <= coherence <= 1
        assert "articles dans 1 source (s), publiés le 30/11 vers 09 h 00" in description and "Mots-clés :" in description
    assert metriques["themes_mixtes"] == sum(m for *_, m in lignes) and "coherence_moyenne" in metriques
    fichier = json.loads((Path(C.GOLD_DIR) / un["run_id"] / "themes.json").read_text(encoding="utf-8"))
    assert {t["titre"] for t in fichier} == {ligne[0] for ligne in lignes}
    assert all({"titre", "description", "mixte", "coherence", "sources", "nom", "mots_cles"} <= set(t) for t in fichier)

    # sans règles lisibles : publié, verdict « indetermine » motivé, tracé dans MLflow, aucun modèle enregistré
    verdict, bilan, mlflow_run_id = conn.execute(
        "SELECT verdict, controle, mlflow_run_id FROM runs WHERE run_id = %s", (un["run_id"],)).fetchone()
    assert un["verdict"] == verdict == "indetermine" and bilan["raison"] and un["publie"]
    assert MlflowClient().get_run(mlflow_run_id).data.tags["verdict"] == "indetermine"
    assert registre.version_de("champion") is None

    deux = job.executer(FIN, conn, encodeur)  # rejoué : cache utilisé, mêmes entrées, mêmes thèmes
    assert deux["embeddings_calcules"] == 0 and deux["nb_themes"] == un["nb_themes"]
    assert conn.execute("SELECT count(DISTINCT hash_entree) FROM runs").fetchone()[0] == 1
    assert {r[0] for r in conn.execute("SELECT run_id FROM themes_courants")} == {deux["run_id"]}


def test_schema_ajoute_titre_et_description_a_une_base_existante(conn):
    """La base de production a été créée avant titre/description et verdict : init() les ajoute sans rien casser."""
    store.init(conn)
    conn.execute("DROP VIEW themes_courants")
    conn.execute("ALTER TABLE themes DROP COLUMN titre, DROP COLUMN description, DROP COLUMN titre_methode, "
                 "DROP COLUMN coherence, DROP COLUMN mixte")
    conn.execute("ALTER TABLE runs DROP COLUMN version_registre, DROP COLUMN candidat, DROP COLUMN verdict, "
                 "DROP COLUMN controle, DROP COLUMN publie, DROP COLUMN mlflow_run_id")
    conn.execute("INSERT INTO runs (run_id, fenetre_fin, statut) VALUES ('ancien', now(), 'succes')")
    conn.execute("INSERT INTO themes (run_id, nom, mots_cles, taille) VALUES ('ancien', 'a · b', '{a,b}', 3)")

    store.init(conn)
    store.init(conn)  # rejouable

    titre, mixte = conn.execute("SELECT titre, mixte FROM themes_courants").fetchone()
    assert titre is None and mixte is False  # l'ancien thème est conservé, sans titre
    assert conn.execute("SELECT verdict, publie FROM runs WHERE run_id = 'ancien'").fetchone() == (None, True)


def regles(dossier, bruit_max=1.0):
    """Écrit des règles adaptées aux dix articles de test (JSON = YAML valide)."""
    contenu = {"seuils": {"part_bruit": {"max": bruit_max}, "part_theme_max": {"max": 1.0}},
               "controle_run": {"min_articles": 10, "criteres": ["part_bruit", "part_theme_max"],
                                "recale_bloque_publication": True},
               "derive": {"jours_consecutifs": 2, "min_runs_par_jour": 2, "min_articles": 10, "fuseau": "Europe/Paris",
                          "maximums": {"psi_sources": 0.25, "ecart_part_bruit": 0.1}}}
    (dossier / "evaluation.yaml").write_text(json.dumps(contenu), encoding="utf-8")


def courants(conn):
    return {r[0] for r in conn.execute("SELECT run_id FROM themes_courants")}


def test_registre_le_pipeline_applique_le_champion(conn, silver, encodeur, monkeypatch):
    regles(silver)
    un = job.executer(FIN, conn, encodeur)
    assert (un["ok"], un["verdict"], un["version"]) == (True, "valide", "1"), un
    fiche = registre.courante()
    assert (fiche["version"], fiche["par_qui"], fiche["parametres"]) == ("1", "amorçage automatique", CFG)

    # modifier clustering.yaml ne change pas la production
    nouveaux = {**CFG, "regroupement": {**CFG["regroupement"], "cluster_selection_method": "eom"}}
    monkeypatch.setattr(C, "charger", lambda path=None: nouveaux)
    deux = job.executer(FIN + timedelta(minutes=30), conn, encodeur)
    assert deux["version"] == "1" and deux["nb_themes"] == un["nb_themes"]
    assert conn.execute("SELECT parametres FROM runs WHERE run_id = %s", (deux["run_id"],)).fetchone()[0] == CFG

    # candidate : nouveaux paramètres, enregistrée, ni publiée ni en service
    essai = job.executer(FIN + timedelta(minutes=60), conn, encodeur, candidat=True)
    assert (essai["verdict"], essai["version"], essai["publie"]) == ("valide", "2", False), essai
    assert courants(conn) == {deux["run_id"]} and registre.courante()["version"] == "1"
    assert str(registre.version_de("candidat").version) == "2"

    registre.promouvoir("2", "Alice")
    trois = job.executer(FIN + timedelta(minutes=90), conn, encodeur)
    assert trois["version"] == "2"
    assert conn.execute("SELECT parametres FROM runs WHERE run_id = %s", (trois["run_id"],)).fetchone()[0] == nouveaux

    # retour arrière : la version 1 revient avec ses paramètres et redonne les mêmes thèmes sur la même fenêtre
    assert registre.retour("Bob") == "1"
    rejeu = job.executer(FIN, conn, encodeur)
    assert (rejeu["version"], rejeu["nb_themes"], rejeu["part_bruit"]) == ("1", un["nb_themes"], un["part_bruit"])
    assert [(v["version"], v["alias"], v["par_qui"]) for v in registre.liste()] == [
        ("1", ["champion"], "Bob"), ("2", ["precedent"], "Alice")]
    for version, nom, message in (("1", "Bob", "déjà en service"), ("9", "Bob", "inconnue"), ("2", " ", "obligatoire")):
        with pytest.raises(ValueError, match=message):
            registre.promouvoir(version, nom)


def test_run_recale_non_publie_et_candidate_recalee_refusee(conn, silver, encodeur):
    regles(silver)
    bon = job.executer(FIN, conn, encodeur)
    regles(silver, bruit_max=-1.0)  # aucun résultat ne peut passer
    mauvais = job.executer(FIN + timedelta(minutes=30), conn, encodeur)
    assert (mauvais["ok"], mauvais["verdict"], mauvais["publie"]) == (True, "recale", False), mauvais
    assert "part_bruit" in mauvais["raison"] and courants(conn) == {bon["run_id"]}
    assert conn.execute("SELECT verdict, publie FROM runs WHERE run_id = %s",
                        (mauvais["run_id"],)).fetchone() == ("recale", False)
    assert "themes_recale" in Path(C.LOG_FILE).read_text(encoding="utf-8")

    assert job.executer(FIN, conn, encodeur, candidat=True)["verdict"] == "recale"
    with pytest.raises(ValueError, match="recale"):
        registre.promouvoir("2", "Alice")
    assert registre.courante()["version"] == "1"


def test_revue_apres_deux_jours_de_derive_tracee_dans_mlflow(conn, silver, encodeur):
    regles(silver)
    assert job.executer(FIN, conn, encodeur)["verdict"] == "valide"
    # une autre source remplace toutes les autres ; les articles du 30/11 à 08:00 restent 24 h dans la fenêtre
    articles().assign(source="autre").to_parquet(silver / "articles_propres.parquet", index=False)
    heures = [FIN + timedelta(hours=1), FIN + timedelta(hours=2),     # jour 1
              FIN + timedelta(hours=15), FIN + timedelta(hours=16)]   # jour 2
    runs = [job.executer(h, conn, encodeur) for h in heures]
    assert [r["verdict"] for r in runs] == ["valide", "valide", "valide", "revue"], runs
    assert runs[-1]["publie"] and "psi_sources" in runs[-1]["raison"]

    traces = [MlflowClient().get_run(conn.execute(
        "SELECT mlflow_run_id FROM runs WHERE run_id = %s", (r["run_id"],)).fetchone()[0]).data for r in runs]
    assert [t.tags["drift_verdict"] for t in traces] == ["OK", "OK", "OK", "ALERTE"]
    assert traces[-1].tags["verdict"] == "revue" and traces[-1].metrics["drift_psi"] > 0.25
    run_mlflow = conn.execute("SELECT mlflow_run_id FROM runs WHERE run_id = %s", (runs[-1]["run_id"],)).fetchone()[0]
    assert {"evaluation.yaml", "controle.json"} <= {a.path for a in MlflowClient().list_artifacts(run_mlflow)}


def test_embeddings_differents_de_ceux_du_champion(conn, silver, encodeur, monkeypatch):
    regles(silver)
    bon = job.executer(FIN, conn, encodeur)
    monkeypatch.setattr(encodeur, "cle", "autres embeddings")
    rate = job.executer(FIN + timedelta(minutes=30), conn, encodeur)
    assert not rate["ok"] and "proposer une nouvelle version" in rate["erreur"] and courants(conn) == {bon["run_id"]}


def test_run_en_echec_trace_sans_remplacer_les_themes(conn, silver, encodeur):
    bon = job.executer(FIN, conn, encodeur)
    vide = job.executer(datetime(2027, 1, 1, tzinfo=timezone.utc), conn, encodeur)
    assert not vide["ok"]
    statut, erreur, nb = conn.execute(
        "SELECT statut, erreur, nb_articles FROM runs WHERE run_id = %s", (vide["run_id"],)).fetchone()
    assert (statut, nb) == ("echec", 0) and "fenêtre" in erreur
    assert {r[0] for r in conn.execute("SELECT run_id FROM themes_courants")} == {bon["run_id"]}
