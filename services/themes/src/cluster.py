"""Regroupement (HDBSCAN) et métriques du résultat. L'étiquette -1 désigne le bruit."""
import numpy as np
from sklearn.cluster import HDBSCAN
from sklearn.metrics import silhouette_score


def regrouper(vecteurs, params):
    """Vecteurs de norme 1 : la distance euclidienne classe alors les voisins comme la distance cosinus."""
    if params["algorithme"] != "hdbscan":
        raise ValueError(f"algorithme non pris en charge : {params['algorithme']}")
    modele = HDBSCAN(min_cluster_size=params["min_cluster_size"], min_samples=params["min_samples"],
                     cluster_selection_method=params["cluster_selection_method"], metric="euclidean", copy=True)
    return modele.fit_predict(np.asarray(vecteurs, dtype=np.float64))


def metriques(vecteurs, labels):
    labels = np.asarray(labels)
    classes = labels[labels >= 0]
    tailles = np.unique(classes, return_counts=True)[1]
    n_themes = len(tailles)
    silhouette = None  # non définie avec moins de 2 thèmes
    if 2 <= n_themes < len(classes):
        silhouette = round(float(silhouette_score(vecteurs[labels >= 0], classes, metric="cosine")), 4)
    return {"nb_themes": n_themes,
            "taille_mediane": float(np.median(tailles)) if n_themes else 0.0,
            "taille_max": int(tailles.max()) if n_themes else 0,
            "part_bruit": round(float((labels < 0).mean()), 4) if len(labels) else 0.0,
            "silhouette": silhouette}
