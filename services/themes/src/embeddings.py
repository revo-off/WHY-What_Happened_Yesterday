"""Vectorisation avec cache : un article n'est recalculé que si son texte ou le modèle change."""
import hashlib
from importlib.metadata import version
from pathlib import Path

import numpy as np


def hash_texte(t):
    return hashlib.sha256(t.encode()).hexdigest()


class Encodeur:
    """Modèle fastembed (ONNX, CPU). `cle` identifie le modèle ET ses poids : elle indexe le cache."""

    def __init__(self, modele):
        from fastembed import TextEmbedding

        self.modele = modele
        self._model = TextEmbedding(model_name=modele)
        # le cache Hugging Face range les poids sous snapshots/<révision>
        chemin = Path(str(getattr(self._model.model, "_model_dir", "")))
        revision = chemin.name[:12] if chemin.parent.name == "snapshots" else "inconnue"
        self.version = f"rev={revision} fastembed={version('fastembed')}"
        self.cle = f"{modele} {self.version}"

    def encoder(self, textes):
        return np.array(list(self._model.embed(list(textes))), dtype=np.float32)


class SansCache:
    """Pour les calculs hors ligne (évaluation, comparaison) : tout est recalculé, sans Postgres."""

    def lire(self, cle, ids):
        return {}

    def ecrire(self, cle, lignes):
        pass


def vectoriser(df, encodeur, cache):
    """df (id, texte) -> (matrice n x d de vecteurs de norme 1, nb calculés). `cache` : lire(cle, ids) / ecrire(cle, lignes)."""
    ids, textes = list(df["id"]), list(df["texte"])
    hashes = [hash_texte(t) for t in textes]
    connus = cache.lire(encodeur.cle, ids)
    manquants = [k for k, (i, h) in enumerate(zip(ids, hashes)) if (i, h) not in connus]
    if manquants:
        nouveaux = encodeur.encoder([textes[k] for k in manquants])
        nouveaux = nouveaux / np.linalg.norm(nouveaux, axis=1, keepdims=True)
        lignes = [(ids[k], hashes[k], v.tolist()) for k, v in zip(manquants, nouveaux)]
        cache.ecrire(encodeur.cle, lignes)
        connus.update({(i, h): v for i, h, v in lignes})
    return np.array([connus[(i, h)] for i, h in zip(ids, hashes)], dtype=np.float32), len(manquants)
