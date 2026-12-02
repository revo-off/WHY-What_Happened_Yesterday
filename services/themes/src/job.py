"""Un run complet et tracé : articles de la fenêtre -> vecteurs -> groupes -> noms -> base + artefacts.

    python -m src.job                              # fenêtre qui se termine maintenant
    python -m src.job --fin 2026-11-30T12:00:00Z   # rejouer une fenêtre passée (sur le silver actuel)
    python -m src.job --candidat                   # essayer clustering.yaml comme nouvelle version, sans publier

Le modèle est celui qui porte l'alias « champion » dans le Model Registry de MLflow. Tant qu'aucun champion
n'existe, les paramètres de config/clustering.yaml sont utilisés et le premier run « valide » l'enregistre.
"""
import argparse
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import pandas as pd

from . import analyse, controle, data, embeddings, registre, store, suivi
from . import config as C

BIBLIOTHEQUES = ("fastembed", "onnxruntime", "scikit-learn", "numpy", "pandas", "mlflow")


def log(**fields):
    ligne = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}, ensure_ascii=False)
    print(ligne, flush=True)
    if C.LOG_FILE:
        os.makedirs(os.path.dirname(C.LOG_FILE) or ".", exist_ok=True)
        with open(C.LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(ligne + "\n")


def versions():
    code = hashlib.sha256()
    for p in sorted(Path(__file__).parent.glob("*.py")):
        code.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return {**{b: version(b) for b in BIBLIOTHEQUES}, "code_sha256": code.hexdigest()[:12]}


def derniere_qualite(path=None):
    """Dernier résultat du contrôle qualité d'après son journal, ou {"ok": None} s'il est inconnu."""
    path = Path(path or C.QUALITY_LOG)
    if path.exists():
        for ligne in reversed(path.read_text(encoding="utf-8").splitlines()):
            evt = json.loads(ligne) if ligne.strip() else {}
            if evt.get("evt") in ("qualite", "qualite_vide", "qualite_erreur"):
                return {"ts": evt.get("ts"), "ok": bool(evt.get("ok")), "controles_ko": evt.get("controles_ko", []),
                        "erreur": evt.get("erreur")}
    return {"ok": None}


def ecrire_artefacts(dossier, df, labels, themes, resume):
    """entree.parquet, affectations.parquet, themes.json, run.json. Renvoie {nom: {chemin, sha256}}."""
    dossier.mkdir(parents=True, exist_ok=True)
    df[["id", "source", "lien", "titre", "extrait", "publie_le", "heure_connue"]].to_parquet(
        dossier / "entree.parquet", index=False)
    pd.DataFrame({"article_id": df["id"], "theme": labels}).to_parquet(dossier / "affectations.parquet", index=False)
    (dossier / "themes.json").write_text(json.dumps(
        [{"theme": t["theme"], "titre": t["titre"], "description": t["description"], "titre_methode": t["titre_methode"],
          "coherence": t["coherence"], "mixte": t["mixte"], "nom": t["nom"], "mots_cles": t["mots_cles"],
          "sources": t["sources"], "taille": len(t["articles"]), "titres": [a[2] for a in t["articles"]]}
         for t in themes], ensure_ascii=False, indent=2), encoding="utf-8")
    (dossier / "run.json").write_text(json.dumps(resume, ensure_ascii=False, indent=2), encoding="utf-8")
    return {p.name: {"chemin": p.as_posix(), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted(dossier.iterdir())}


def executer(fin=None, conn=None, encodeur=None, candidat=False):
    """Renvoie un résumé JSON-sérialisable ; ok=False si le run a échoué (la raison est dans la table runs).
    candidat : calcule avec clustering.yaml une nouvelle version, enregistrée sans être publiée."""
    if conn is None:
        with store.connect() as c:
            return executer(fin, c, encodeur, candidat)
    t0 = time.monotonic()
    fin = fin or datetime.now(timezone.utc)
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    store.init(conn)
    store.ouvrir_run(conn, run_id, fin)
    try:
        champion = registre.version_de("champion")
        if candidat and champion is None:
            raise ValueError("aucun champion : un premier run « valide » doit d'abord enregistrer le modèle")
        # production : le modèle du registre que ce run applique ; absent pour un essai ou avant le premier champion
        production = registre.charger() if champion and not candidat else None
        contenu = registre.contenu(production) if production else None
        version_registre = str(champion.version) if production else None
        cfg = contenu["parametres"] if production else C.charger()
        qualite = derniere_qualite()
        libs = versions()
        store.noter(conn, run_id, parametres=cfg, versions=libs, qualite=qualite,
                    version_registre=version_registre, candidat=candidat, publie=not candidat)

        df, debut = data.charger_fenetre(C.SILVER_DIR, fin, cfg["fenetre_heures"])
        entree = data.empreinte(df)
        store.noter(conn, run_id, fenetre_debut=debut, nb_articles=len(df), hash_entree=entree)
        minimum = cfg["regroupement"]["min_cluster_size"] * 2
        if len(df) < minimum:
            raise ValueError(f"{len(df)} article(s) dans la fenêtre, il en faut au moins {minimum}")

        encodeur = encodeur or embeddings.Encodeur(cfg["embedding"]["modele"])
        store.noter(conn, run_id, modele=encodeur.modele, modele_version=encodeur.version)
        if production and encodeur.cle != contenu["modele"]:
            raise ValueError(f"embeddings chargés « {encodeur.cle} » différents de ceux de la version "
                             f"{version_registre} « {contenu['modele']} » : proposer une nouvelle version")
        vecteurs, calcules = embeddings.vectoriser(df, encodeur, store.CachePostgres(conn))

        predits = registre.predire(production, vecteurs) if production else None
        res = analyse.analyser(df, vecteurs, cfg, predits)
        labels, noms, fiches = res["labels"], res["noms"], res["fiches"]
        mesures = {**res["mesures"], "embeddings_calcules": calcules, "embeddings_en_cache": len(df) - calcules}

        historique = store.historique_derive(conn, version_registre, fin) if production else []
        bilan = controle.verifier(df, vecteurs, mesures, contenu["reference"] if production else None,
                                  historique, fin)
        publie = bilan.pop("publier") and not candidat
        # nouvelle version : la candidate demandée, ou le premier champion au premier run validé
        amorcage = champion is None and bilan["verdict"] == "valide"
        inscription = {"parametres": cfg, "modele": encodeur.cle,
                       "reference": controle.reference(df, vecteurs, mesures)} if candidat or amorcage else None
        themes = []
        for c, info in noms.items():
            articles = [(r.id, r.source, r.titre, r.lien, r.publie_le.to_pydatetime())
                        for r in df[labels == c].itertuples()]
            themes.append({"theme": c, **info, **fiches[c], "articles": articles})
        themes.sort(key=lambda t: -len(t["articles"]))

        resume = {"run_id": run_id, "fenetre_debut": debut.isoformat(), "fenetre_fin": fin.isoformat(),
                  "nb_articles": len(df), "hash_entree": entree, "modele": encodeur.modele,
                  "modele_version": encodeur.version, "parametres": cfg, "versions": libs, "qualite": qualite,
                  "metriques": mesures, "candidat": candidat, "verdict": bilan["verdict"], "publie": publie,
                  "controle": bilan}
        mlflow_run_id, nouvelle = suivi.tracer(run_id, cfg, encodeur.cle, mesures, bilan, version_registre,
                                               candidat, publie, inscription)
        version_registre = nouvelle or version_registre
        resume.update(version_registre=version_registre, mlflow_run_id=mlflow_run_id)
        artefacts = ecrire_artefacts(Path(C.GOLD_DIR) / run_id, df, labels, themes, resume)
        mesures["duree_s"] = round(time.monotonic() - t0, 1)
        store.publier(conn, run_id, themes, metriques=mesures, artefacts=artefacts,
                      version_registre=version_registre, mlflow_run_id=mlflow_run_id, verdict=bilan["verdict"],
                      controle=bilan, publie=publie)
        if amorcage:  # après la publication : le champion désigne toujours un run abouti
            registre.promouvoir(nouvelle, "amorçage automatique")
    except Exception as ex:  # noqa: BLE001 - tout échec doit laisser une trace dans la table runs
        erreur = f"{type(ex).__name__}: {ex}"
        store.echec(conn, run_id, erreur)
        log(evt="themes_erreur", niveau="ERROR", run_id=run_id, erreur=erreur)
        return {"ok": False, "run_id": run_id, "erreur": erreur}
    sortie = {"ok": True, "run_id": run_id, "nb_articles": len(df), **mesures, "version": version_registre,
              "verdict": bilan["verdict"], "raison": bilan["raison"], "publie": publie}
    log(evt="themes", **sortie)
    if bilan["verdict"] in ("recale", "revue"):
        log(evt=f"themes_{bilan['verdict']}", niveau="WARNING", run_id=run_id, version=version_registre,
            raison=bilan["raison"])
    return sortie


def main():
    ap = argparse.ArgumentParser(description="Calcule les thèmes d'une fenêtre d'articles et trace le run.")
    ap.add_argument("--fin", help="fin de la fenêtre, ISO 8601 (défaut : maintenant ; sans fuseau = UTC)")
    ap.add_argument("--candidat", action="store_true",
                    help="essayer clustering.yaml comme nouvelle version du modèle (non publiée)")
    args = ap.parse_args()
    fin = None
    if args.fin:
        fin = datetime.fromisoformat(args.fin.replace("Z", "+00:00"))
        fin = fin if fin.tzinfo else fin.replace(tzinfo=timezone.utc)
    sortie = executer(fin, candidat=args.candidat)
    if not args.candidat and fin is None:  # ni un essai ni un rejeu
        from . import auto  # ici pour éviter l'import circulaire
        auto.apres_run(sortie)
    raise SystemExit(0 if sortie["ok"] else 1)


if __name__ == "__main__":
    main()
