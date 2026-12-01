"""Le modèle « thèmes » tel qu'il est enregistré dans le Model Registry de MLflow (« models from code »).

Entrée : une colonne `vecteur` (embeddings de norme 1). Sortie : une colonne `theme` (-1 = bruit).
`contenu` (artefact version.json) : parametres, modele (nom + révision des embeddings), reference de dérive.
"""
import json
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd

from src import cluster


class ModeleThemes(mlflow.pyfunc.PythonModel):
    def load_context(self, context):
        self.contenu = json.loads(Path(context.artifacts["version"]).read_text(encoding="utf-8"))

    def predict(self, context, model_input, params=None):
        vecteurs = np.vstack(model_input["vecteur"].to_numpy())
        return pd.DataFrame({"theme": cluster.regrouper(vecteurs, self.contenu["parametres"]["regroupement"])})


mlflow.models.set_model(ModeleThemes())
