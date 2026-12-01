"""Lecture du bronze, normalisation, application des règles, écriture des sorties."""
import json
from pathlib import Path

import pandas as pd

from . import config as C
from .normalize import borner, corriger_encodage, date_depuis_lien, normaliser_texte, vers_utc
from .rules import appliquer_regles

COLONNES_BRUT = ("id", "source", "lien", "titre", "resume", "publie_le", "recupere_le", "rubrique")


def charger_brut(bronze=None):
    """Un item brut = un fichier <source>/<id>.json. `brut_path` est relatif au dossier parent du bronze
    (ex. bronze/lemonde/<id>.json) : c'est le fil de traçabilité d'un article propre vers son brut."""
    bronze = Path(bronze or C.BRONZE_DIR)
    lignes = []
    for p in sorted(bronze.glob("*/*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        lignes.append({**{k: d.get(k) for k in COLONNES_BRUT}, "brut_path": p.relative_to(bronze.parent).as_posix()})
    return pd.DataFrame(lignes, columns=[*COLONNES_BRUT, "brut_path"])


def preparer(brut):
    """Items bruts -> table normalisée (HTML retiré, encodage réparé, dates UTC, extrait borné). Renvoie (df, nb réparés)."""
    df = pd.DataFrame({
        "id": brut["id"], "source": brut["source"], "lien": brut["lien"],
        "titre": brut["titre"].map(normaliser_texte),
        "resume": brut["resume"].map(normaliser_texte).map(borner),
        "rubrique_txt": brut["rubrique"].map(lambda r: " ".join(r) if isinstance(r, list) else ""),
        "publie_utc": pd.to_datetime(brut["publie_le"].map(vers_utc), utc=True, errors="coerce"),
        "recupere_utc": pd.to_datetime(brut["recupere_le"].map(vers_utc), utc=True, errors="coerce"),
        "brut_path": brut["brut_path"],
    })
    # flux sans date (Le Parisien) : jour lu dans le lien du flux, uniquement quand publie_le est absent
    manque = df["publie_utc"].isna()
    df["heure_connue"] = ~manque  # False : date lue dans le lien (jour seul, minuit UTC), pas une heure de publication
    df.loc[manque, "publie_utc"] = pd.to_datetime(df.loc[manque, "lien"].map(date_depuis_lien), utc=True, errors="coerce")
    repares = sum(corriger_encodage(t) != t or corriger_encodage(r) != r for t, r in zip(brut["titre"], brut["resume"]))
    return df, int(repares)


def traiter(bronze=None):
    """Bronze -> (brut, df avec colonne `regle`, matrice des règles touchées, nb d'encodages réparés)."""
    brut = charger_brut(bronze)
    df, repares = preparer(brut)
    df, touches = appliquer_regles(df)
    return brut, df, touches, repares


def lire_journal(path=None):
    path = Path(path or C.COLLECTE_LOG)
    if not path.exists():
        return pd.DataFrame()
    return pd.DataFrame([json.loads(ligne) for ligne in path.read_text(encoding="utf-8").splitlines() if ligne.strip()])


def dernier_passage(journal):
    """Dernier événement `run` du collecteur (dict) ou None."""
    if journal.empty or "evt" not in journal:
        return None
    runs = journal[journal["evt"] == "run"]
    return None if runs.empty else runs.iloc[-1].to_dict()


def tracer(df, item_id, base=None):
    """D'un article (propre ou rejeté), retrouve l'item brut. `base` = dossier parent du bronze (/data)."""
    ligne = df.loc[df["id"] == item_id].iloc[0]
    base = Path(base or Path(C.BRONZE_DIR).parent)
    brut = json.loads((base / ligne["brut_path"]).read_text(encoding="utf-8"))
    return {"article": {"id": ligne["id"], "source": ligne["source"], "titre": ligne["titre"], "regle": ligne["regle"]},
            "brut_path": ligne["brut_path"],
            "brut": {k: brut.get(k) for k in ("lien", "titre", "publie_le", "recupere_le", "rubrique")}}


def ecrire_sorties(df, rapport_md, jour, silver=None, rapports=None):
    """articles_propres.parquet, rejets.parquet (silver) et data/rapports/qualite-<jour>.md.
    Contrat : titre, extrait court, lien, date, source — aucune donnée personnelle (ni auteur, ni payload)."""
    silver, rapports = Path(silver or C.SILVER_DIR), Path(rapports or C.RAPPORTS_DIR)
    silver.mkdir(parents=True, exist_ok=True)
    rapports.mkdir(parents=True, exist_ok=True)
    propres = df[df["regle"].isna()]
    rejets = df[df["regle"].notna()]
    propres[["id", "source", "lien", "titre", "resume", "publie_utc", "heure_connue", "brut_path"]].rename(
        columns={"resume": "extrait", "publie_utc": "publie_le"}).to_parquet(silver / "articles_propres.parquet", index=False)
    rejets[["id", "source", "lien", "titre", "regle", "doublon_de", "brut_path"]].to_parquet(silver / "rejets.parquet", index=False)
    chemin = rapports / f"qualite-{jour}.md"
    chemin.write_text(rapport_md, encoding="utf-8")
    return chemin
