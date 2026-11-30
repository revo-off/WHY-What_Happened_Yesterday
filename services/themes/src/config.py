"""Chemins, surchargés par variables d'environnement. Les paramètres du modèle sont dans config/clustering.yaml."""
import os
from pathlib import Path

import yaml

SILVER_DIR = os.getenv("SILVER_DIR", "/data/silver")
GOLD_DIR = os.getenv("GOLD_DIR", "/data/gold")                      # artefacts : un dossier par run
CONFIG_FILE = os.getenv("CLUSTERING_FILE", "/config/clustering.yaml")
QUALITY_LOG = os.getenv("QUALITY_LOG", "/logs/qualite.jsonl")
LOG_FILE = os.getenv("LOG_FILE", "/logs/themes.jsonl")


def charger(path=None):
    return yaml.safe_load(Path(path or CONFIG_FILE).read_text(encoding="utf-8"))
