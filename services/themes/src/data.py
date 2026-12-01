"""Entrée d'un run : les articles propres publiés dans la fenêtre, et leur empreinte."""
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd


def texte(titre, extrait):
    """Texte vectorisé : titre + extrait (le titre seul si l'extrait manque)."""
    titre = titre if isinstance(titre, str) else ""
    extrait = extrait if isinstance(extrait, str) else ""
    return f"{titre}. {extrait}" if extrait else titre


def charger_fenetre(silver_dir, fin, heures):
    """Articles avec fin - heures < publie_le <= fin, triés par id (ordre stable = run rejouable)."""
    df = pd.read_parquet(Path(silver_dir) / "articles_propres.parquet")
    debut = fin - timedelta(hours=heures)
    df = df[(df["publie_le"] > debut) & (df["publie_le"] <= fin)].sort_values("id").reset_index(drop=True)
    if "heure_connue" not in df:  # silver écrit avant l'ajout de la colonne
        df["heure_connue"] = True
    df["texte"] = [texte(t, e) for t, e in zip(df["titre"], df["extrait"])]
    return df, debut


def empreinte(df):
    """SHA-256 des couples (id, texte) : deux runs de même empreinte ont vu exactement les mêmes données."""
    lignes = (json.dumps([i, t], ensure_ascii=False) for i, t in zip(df["id"], df["texte"]))
    return hashlib.sha256("\n".join(lignes).encode()).hexdigest()
