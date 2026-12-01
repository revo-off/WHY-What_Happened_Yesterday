"""Embeddings et cache sur dix articles (vrai modèle), regroupement, nommage, et run complet tracé en base.

Le modèle est téléchargé au premier passage (~220 Mo). Les tests de base de données demandent TEST_DATABASE_URL.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import cluster, data, embeddings, job, naming, store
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
def silver(tmp_path, monkeypatch):
    articles().to_parquet(tmp_path / "articles_propres.parquet", index=False)
    monkeypatch.setattr(C, "SILVER_DIR", str(tmp_path))
    monkeypatch.setattr(C, "GOLD_DIR", str(tmp_path / "gold"))
    monkeypatch.setattr(C, "LOG_FILE", str(tmp_path / "themes.jsonl"))
    monkeypatch.setattr(C, "QUALITY_LOG", str(tmp_path / "qualite.jsonl"))
    monkeypatch.setattr(C, "charger", lambda path=None: CFG)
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

    deux = job.executer(FIN, conn, encodeur)  # rejoué : cache utilisé, mêmes entrées, mêmes thèmes
    assert deux["embeddings_calcules"] == 0 and deux["nb_themes"] == un["nb_themes"]
    assert conn.execute("SELECT count(DISTINCT hash_entree) FROM runs").fetchone()[0] == 1
    assert {r[0] for r in conn.execute("SELECT run_id FROM themes_courants")} == {deux["run_id"]}


def test_schema_ajoute_titre_et_description_a_une_base_existante(conn):
    """La base de production a été créée avant titre/description : init() doit les ajouter sans rien casser."""
    store.init(conn)
    conn.execute("DROP VIEW themes_courants")
    conn.execute("ALTER TABLE themes DROP COLUMN titre, DROP COLUMN description, DROP COLUMN titre_methode, "
                 "DROP COLUMN coherence, DROP COLUMN mixte")
    conn.execute("INSERT INTO runs (run_id, fenetre_fin, statut) VALUES ('ancien', now(), 'succes')")
    conn.execute("INSERT INTO themes (run_id, nom, mots_cles, taille) VALUES ('ancien', 'a · b', '{a,b}', 3)")

    store.init(conn)
    store.init(conn)  # rejouable

    titre, mixte = conn.execute("SELECT titre, mixte FROM themes_courants").fetchone()
    assert titre is None and mixte is False  # l'ancien thème est conservé, sans titre


def test_run_en_echec_trace_sans_remplacer_les_themes(conn, silver, encodeur):
    bon = job.executer(FIN, conn, encodeur)
    vide = job.executer(datetime(2027, 1, 1, tzinfo=timezone.utc), conn, encodeur)
    assert not vide["ok"]
    statut, erreur, nb = conn.execute(
        "SELECT statut, erreur, nb_articles FROM runs WHERE run_id = %s", (vide["run_id"],)).fetchone()
    assert (statut, nb) == ("echec", 0) and "fenêtre" in erreur
    assert {r[0] for r in conn.execute("SELECT run_id FROM themes_courants")} == {bon["run_id"]}
