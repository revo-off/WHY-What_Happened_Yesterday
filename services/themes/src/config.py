"""Chemins, surchargés par variables d'environnement. Les paramètres du modèle sont dans config/clustering.yaml."""
import os
from pathlib import Path

import yaml

SILVER_DIR = os.getenv("SILVER_DIR", "/data/silver")
GOLD_DIR = os.getenv("GOLD_DIR", "/data/gold")                      # artefacts : un dossier par run
CONFIG_FILE = os.getenv("CLUSTERING_FILE", "/config/clustering.yaml")
FEEDS_FILE = os.getenv("FEEDS_FILE", "/config/sources.yml")          # noms lisibles des sources
EVALUATION_FILE = os.getenv("EVALUATION_FILE", "/config/evaluation.yaml")  # seuils et règle de dérive
EVAL_DIR = os.getenv("EVAL_DIR", "/eval")                             # fenêtre figée et échantillon relu, versionnés
MODELE_NOM = os.getenv("MODELE_NOM", "why_themes")                    # nom dans le Model Registry de MLflow
# Le serveur MLflow est désigné par la variable standard MLFLOW_TRACKING_URI.
QUALITY_LOG = os.getenv("QUALITY_LOG", "/logs/qualite.jsonl")
LOG_FILE = os.getenv("LOG_FILE", "/logs/themes.jsonl")


def noms_sources(path=None):
    """{id: nom} des sources de config/sources.yml ; vide si le fichier est illisible (on affiche alors l'identifiant)."""
    try:
        feeds = yaml.safe_load(Path(path or FEEDS_FILE).read_text(encoding="utf-8"))["feeds"]
        return {f["id"]: f.get("name", f["id"]) for f in feeds}
    except Exception:  # noqa: BLE001 - les noms sont décoratifs : un fichier absent ne doit pas faire échouer un run
        return {}


def charger(path=None):
    return yaml.safe_load(Path(path or CONFIG_FILE).read_text(encoding="utf-8"))
