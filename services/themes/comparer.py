"""Compare les approches de regroupement (et, au besoin, les modèles d'embeddings) sur les mêmes articles.

    python comparer.py                                  # les 24 h qui finissent au dernier article du silver
    python comparer.py --entree .../entree.parquet      # exactement les articles d'un run passé
    python comparer.py --grille                         # effet des réglages HDBSCAN sur le bruit
    python comparer.py --modele A --modele B            # comparer deux modèles d'embeddings
    python comparer.py --export /data/comparaison       # CSV à annoter à la main

Ne touche ni à la base ni aux thèmes en production. BERTopic est ignoré s'il n'est pas installé
(requirements-compare.txt).

Critères du tableau :
  themes, mediane, max   nombre et taille des groupes (un max énorme = groupe fourre-tout)
  bruit                  part des articles laissés sans thème
  silhouette             séparation des groupes, de -1 à 1, calculée sans le bruit
  cohesion               similarité cosinus moyenne entre un article et le centre de son thème
  multi                  part des thèmes couverts par au moins 2 sources (un événement est repris par plusieurs médias)
  stabilite              accord (ARI, 1 = identique) entre le résultat complet et celui obtenu sans 10 % des articles
  duree                  secondes pour un regroupement
"""
import argparse
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.metrics import adjusted_rand_score

from src import cluster, data, embeddings, naming
from src import config as C


class SansCache:
    """La comparaison recalcule les vecteurs : elle n'a pas besoin de Postgres."""

    def lire(self, cle, ids):
        return {}

    def ecrire(self, cle, lignes):
        pass


def parametres():
    chemin = Path(C.CONFIG_FILE)
    if not chemin.exists() and "CLUSTERING_FILE" not in os.environ:
        chemin = Path(__file__).resolve().parents[2] / "config" / "clustering.yaml"  # lancé depuis le dépôt
    return C.charger(chemin)


def charger_articles(entree, heures):
    chemin = Path(entree) if entree else Path(C.SILVER_DIR) / "articles_propres.parquet"
    df = pd.read_parquet(chemin)
    if not entree:
        df = df[df["publie_le"] > df["publie_le"].max() - timedelta(hours=heures)]
    df = df.sort_values("id").reset_index(drop=True)
    df["texte"] = [data.texte(t, e) for t, e in zip(df["titre"], df["extrait"])]
    return df, chemin


def hdbscan(regroupement, **changements):
    params = {**regroupement, **changements}
    return lambda textes, vecteurs: cluster.regrouper(vecteurs, params)


def kmeans(k):
    return lambda textes, vecteurs: KMeans(k, n_init=10, random_state=0).fit_predict(vecteurs)


def pca_puis_hdbscan(regroupement, dimensions):
    """Réduction par PCA, vecteurs renormalisés, puis HDBSCAN. Les métriques restent calculées sur les vecteurs complets."""
    def regrouper(textes, vecteurs):
        reduits = PCA(n_components=dimensions, random_state=0).fit_transform(vecteurs)
        return cluster.regrouper(reduits / np.linalg.norm(reduits, axis=1, keepdims=True), regroupement)
    return regrouper


def approches(regroupement, grille=False):
    """[(nom, fonction(textes, vecteurs) -> étiquettes)] ; -1 = article sans thème."""
    if grille:
        return [(f"HDBSCAN {m} taille={t} samples={s}",
                 hdbscan(regroupement, cluster_selection_method=m, min_cluster_size=t, min_samples=s))
                for m in ("leaf", "eom") for t in (3, 4, 5) for s in (1, 2, 3)]

    essais = [("KMeans k=15", kmeans(15)), ("KMeans k=40", kmeans(40))]
    for methode in ("leaf", "eom"):
        retenu = " (retenu)" if methode == regroupement["cluster_selection_method"] else ""
        essais.append((f"HDBSCAN {methode}{retenu}", hdbscan(regroupement, cluster_selection_method=methode)))
    essais += [(f"PCA {d} + HDBSCAN", pca_puis_hdbscan(regroupement, d)) for d in (5, 15, 50)]

    try:
        from bertopic import BERTopic
        from umap import UMAP
    except ImportError:
        print("BERTopic non installé : approche ignorée (voir requirements-compare.txt).", file=sys.stderr)
        return essais

    def bertopic(graine, **options):
        def regrouper(textes, vecteurs):
            reduction = UMAP(n_neighbors=15, n_components=5, min_dist=0.0, metric="cosine", random_state=graine)
            modele = BERTopic(umap_model=reduction, vectorizer_model=CountVectorizer(**naming.VECTORISEUR), **options)
            return np.array(modele.fit_transform(textes, vecteurs)[0])
        return regrouper

    regle = {"language": "multilingual", "min_topic_size": 3}
    return essais + [("BERTopic défaut", bertopic(0)),
                     ("BERTopic réglé, graine 0", bertopic(0, **regle)),
                     ("BERTopic réglé, graine 1", bertopic(1, **regle))]


def cohesion(vecteurs, labels):
    """Moyenne, sur les articles classés, de leur similarité cosinus au centre de leur thème."""
    similarites = []
    for c in np.unique(labels[labels >= 0]):
        groupe = vecteurs[labels == c]
        centre = groupe.mean(axis=0)
        similarites.extend(groupe @ (centre / np.linalg.norm(centre)))
    return float(np.mean(similarites)) if similarites else float("nan")


def part_multi_sources(sources, labels):
    nb = [len(set(sources[labels == c])) for c in np.unique(labels[labels >= 0])]
    return float(np.mean([n >= 2 for n in nb])) if nb else float("nan")


def stabilite(fonction, textes, vecteurs, reference, essais):
    """On retire 10 % des articles au hasard et on regroupe à nouveau. Le bruit compte comme une classe."""
    hasard = np.random.default_rng(0)  # mêmes tirages pour toutes les approches
    scores = []
    for _ in range(essais):
        garde = np.sort(hasard.choice(len(textes), int(len(textes) * 0.9), replace=False))
        labels = fonction([textes[i] for i in garde], vecteurs[garde])
        scores.append(adjusted_rand_score(reference[garde], labels))
    return float(np.mean(scores)) if scores else float("nan")


def mesurer(nom, fonction, df, vecteurs, essais_stabilite):
    textes = list(df["texte"])
    t0 = time.perf_counter()
    labels = np.asarray(fonction(textes, vecteurs))
    duree = time.perf_counter() - t0
    m = cluster.metriques(vecteurs, labels)
    ligne = {"approche": nom, "themes": m["nb_themes"], "mediane": m["taille_mediane"], "max": m["taille_max"],
             "bruit": m["part_bruit"], "silhouette": m["silhouette"], "cohesion": cohesion(vecteurs, labels),
             "multi": part_multi_sources(df["source"].to_numpy(), labels),
             "stabilite": stabilite(fonction, textes, vecteurs, labels, essais_stabilite), "duree": duree}
    return ligne, labels


def afficher_themes(nom, df, labels, nb_themes, nb_titres):
    """Les plus gros thèmes d'une approche, nommés de la même façon pour toutes, avec quelques titres."""
    print(f"\n=== {nom}")
    noms = naming.nommer(list(df["texte"]), labels)
    for c in sorted(noms, key=lambda c: -(labels == c).sum())[:nb_themes]:
        print(f"  [{(labels == c).sum()}] {noms[c]['nom']}")
        for titre in df["titre"][labels == c].head(nb_titres):
            print(f"        - {titre[:100]}")


def exporter(dossier, nom, df, labels):
    """Un CSV par approche, avec une colonne vide `juste` à remplir (1 = l'article est bien dans son thème)."""
    noms = naming.nommer(list(df["texte"]), labels)
    table = df[["source", "titre", "lien"]].assign(
        theme=labels, nom_theme=[noms[c]["nom"] if c >= 0 else "(bruit)" for c in labels], juste="")
    fichier = Path(dossier) / ("".join(c if c.isalnum() else "_" for c in nom).strip("_") + ".csv")
    fichier.parent.mkdir(parents=True, exist_ok=True)
    table.sort_values(["theme", "source"]).to_csv(fichier, index=False, sep=";", encoding="utf-8-sig")


def main():
    ap = argparse.ArgumentParser(description="Compare les regroupements sur les mêmes articles.")
    ap.add_argument("--entree", help="parquet d'articles à utiliser tel quel (ex. data/gold/<run_id>/entree.parquet)")
    ap.add_argument("--modele", action="append", help="modèle d'embeddings fastembed (répétable)")
    ap.add_argument("--grille", action="store_true", help="essayer les réglages HDBSCAN au lieu des approches")
    ap.add_argument("--stabilite", type=int, default=5, help="nombre de tirages pour la stabilité (0 = non mesurée)")
    ap.add_argument("--themes", type=int, default=5, help="nombre de thèmes montrés par approche (0 = aucun)")
    ap.add_argument("--titres", type=int, default=3, help="nombre de titres montrés par thème")
    ap.add_argument("--export", help="dossier où écrire un CSV d'affectations par approche")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console ou redirection Windows

    cfg = parametres()
    df, chemin = charger_articles(args.entree, cfg["fenetre_heures"])
    if len(df) < 50:
        raise SystemExit(f"{len(df)} article(s) dans {chemin} : il en faut au moins 50 pour comparer.")
    print(f"Articles : {len(df)} ({chemin})\nPubliés du {df['publie_le'].min()} au {df['publie_le'].max()}")
    print(f"Empreinte de l'entrée : {data.empreinte(df)[:12]}")

    lignes = []
    for numero, modele in enumerate(args.modele or [cfg["embedding"]["modele"]], 1):
        encodeur = embeddings.Encodeur(modele)
        t0 = time.perf_counter()
        vecteurs, _ = embeddings.vectoriser(df, encodeur, SansCache())
        print(f"\nModèle {numero} : {encodeur.cle}\n  {vecteurs.shape[1]} dimensions, "
              f"{time.perf_counter() - t0:.1f} s pour vectoriser")
        for nom, fonction in approches(cfg["regroupement"], args.grille):
            nom = f"M{numero} {nom}" if args.modele and len(args.modele) > 1 else nom
            ligne, labels = mesurer(nom, fonction, df, vecteurs, args.stabilite)
            lignes.append(ligne)
            if args.themes and not args.grille:
                afficher_themes(nom, df, labels, args.themes, args.titres)
            if args.export:
                exporter(args.export, nom, df, labels)

    formats = {"mediane": "{:.0f}", "bruit": "{:.0%}", "silhouette": "{:.2f}", "cohesion": "{:.2f}",
               "multi": "{:.0%}", "stabilite": "{:.2f}", "duree": "{:.1f}"}
    tableau = pd.DataFrame(lignes)
    for colonne, f in formats.items():
        tableau[colonne] = tableau[colonne].map(lambda v, f=f: "-" if pd.isna(v) else f.format(v))
    print("\n" + tableau.to_string(index=False))
    print("\nSilhouette et cohésion ignorent le bruit : les lire avec la colonne bruit.")
    if args.modele and len(args.modele) > 1:
        print("Entre deux modèles d'embeddings, silhouette et cohésion ne se comparent pas (espaces différents).")


if __name__ == "__main__":
    main()
