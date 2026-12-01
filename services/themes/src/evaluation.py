"""Évaluation automatique du regroupement avec MLflow, sur une fenêtre figée et un échantillon relu à la main.

    python -m src.evaluation preparer --entree /data/gold/<run_id>/entree.parquet   # fige la fenêtre, CSV à relire
    python -m src.evaluation evaluer                       # paramètres de clustering.yaml
    python -m src.evaluation evaluer --version champion    # une version du registre (numéro ou alias)

Seuils : config/evaluation.yaml. Fichiers : dossier eval/ (versionné). Ne touche ni à la base ni aux thèmes.
Chaque évaluation est un run MLflow qui garde les métriques, la règle et l'échantillon relu.
Code de sortie de `evaluer` : 0 réussi, 1 au moins un seuil non respecté, 2 incomplet (échantillon pas assez relu).
"""
import argparse
import sys
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
import yaml
from mlflow import MlflowClient
from mlflow.models import make_metric
from sklearn.metrics import adjusted_rand_score

from . import analyse, cluster, data, embeddings, registre, seuils, suivi
from . import config as C

EXPERIENCE = "why_themes_evaluation"
ISOLE = {"isole", "isolé"}  # valeur de `evenement` pour un article qui n'a aucun pareil
COLONNES = ["article_id", "theme_propose", "selection", "source", "titre", "extrait",
            "evenement", "relecteur", "relu_le"]
CODES = {"reussi": 0, "echec": 1, "incomplet": 2}


# --- mesures ----------------------------------------------------------------------------------
def paires(evenements, labels):
    """(précision, rappel) sur les paires d'articles. evenements : texte relu ; labels : thème prédit, -1 = bruit.

    Un article « isole » ne forme de paire avec aucun autre ; un article en bruit n'est groupé avec aucun autre.
    None si la mesure n'a pas de paire à compter.
    """
    cles = [f"isole#{k}" if e.strip().lower() in ISOLE else e.strip().lower() for k, e in enumerate(evenements)]
    attendu = pd.factorize(pd.Series(cles, dtype=object))[0]
    predit = np.asarray(labels)
    i, j = np.triu_indices(len(attendu), 1)
    memes_attendus = attendu[i] == attendu[j]
    memes_predits = (predit[i] == predit[j]) & (predit[i] >= 0)
    justes = int((memes_attendus & memes_predits).sum())
    precision = justes / int(memes_predits.sum()) if memes_predits.any() else None
    rappel = justes / int(memes_attendus.sum()) if memes_attendus.any() else None
    return precision, rappel


def _metrique(nom, rang):
    """Métrique MLflow : précision (rang 0) ou rappel (rang 1) par paires ; NaN si non définie."""
    def calculer(predictions, targets, metrics):
        valeur = paires(list(targets), predictions.to_numpy())[rang]
        return float("nan") if valeur is None else valeur

    return make_metric(eval_fn=calculer, greater_is_better=True, name=nom)


def stabilite(fonction, textes, vecteurs, reference, essais, part_gardee=0.9):
    """On retire des articles au hasard et on regroupe à nouveau. Le bruit compte comme une classe."""
    hasard = np.random.default_rng(0)  # mêmes tirages d'un appel à l'autre
    scores = []
    for _ in range(essais):
        garde = np.sort(hasard.choice(len(textes), int(len(textes) * part_gardee), replace=False))
        labels = fonction([textes[i] for i in garde], vecteurs[garde])
        scores.append(adjusted_rand_score(reference[garde], labels))
    return float(np.mean(scores)) if scores else float("nan")


# --- échantillon ------------------------------------------------------------------------------
def choisir(labels, vecteurs, taille, voisins=3, graine=0):
    """{indice: raison}. Des thèmes entiers (précision), leurs plus proches voisins extérieurs (événements coupés
    ou articles laissés en bruit à tort) puis du bruit tiré au hasard."""
    hasard = np.random.default_rng(graine)
    choisis = {}
    for c in hasard.permutation(np.unique(labels[labels >= 0])):
        membres = np.flatnonzero(labels == c)
        if choisis and len(choisis) + len(membres) + voisins > int(taille * 0.8):  # garder une part de bruit au hasard
            break
        for i in membres:
            choisis[int(i)] = "theme"
        proches = np.argsort(-(vecteurs @ vecteurs[membres].mean(axis=0)), kind="stable")
        for i in [i for i in proches if labels[i] != c][:voisins]:
            choisis.setdefault(int(i), "voisin")
    for reste in (np.flatnonzero(labels < 0), np.arange(len(labels))):  # d'abord le bruit, sinon n'importe quoi
        for i in hasard.permutation(reste):
            if len(choisis) >= taille:
                return choisis
            choisis.setdefault(int(i), "bruit" if labels[i] < 0 else "complement")
    return choisis


def preparer(entree, dossier, cfg, regles, encodeur, taille=250, forcer=False):
    """Écrit la fenêtre figée et le CSV à relire. Refuse d'écraser un échantillon sans `forcer`."""
    dossier = Path(dossier)
    fenetre = dossier / regles["echantillon"]["fenetre"]
    annotations = dossier / regles["echantillon"]["annotations"]
    if not forcer and (fenetre.exists() or annotations.exists()):
        raise FileExistsError(f"échantillon déjà présent dans {dossier} : --forcer pour le remplacer (relecture perdue)")
    df = data.lire_articles(entree)
    vecteurs, _ = embeddings.vectoriser(df, encodeur, embeddings.SansCache())
    res = analyse.analyser(df, vecteurs, cfg)
    labels = res["labels"]
    lignes = []
    for i, raison in choisir(labels, vecteurs, min(taille, len(df))).items():
        c = int(labels[i])
        lignes.append({"article_id": df["id"][i], "theme_propose": f"{c} {res['noms'][c]['nom']}" if c >= 0 else "bruit",
                       "selection": raison, "source": df["source"][i], "titre": df["titre"][i],
                       "extrait": df["extrait"][i], "evenement": "", "relecteur": "", "relu_le": ""})
    dossier.mkdir(parents=True, exist_ok=True)
    df.drop(columns="texte").to_parquet(fenetre, index=False)
    pd.DataFrame(lignes, columns=COLONNES).sort_values(["theme_propose", "article_id"]).to_csv(
        annotations, index=False, sep=";", encoding="utf-8-sig")
    return len(df), len(lignes)


def lire_annotations(chemin):
    """CSV relu. Accepte aussi l'encodage d'Excel en français (cp1252)."""
    options = dict(sep=";", dtype=str, keep_default_na=False)
    try:
        df = pd.read_csv(chemin, encoding="utf-8-sig", **options)
    except UnicodeDecodeError:
        df = pd.read_csv(chemin, encoding="cp1252", **options)
    manquantes = {"article_id", "evenement", "relecteur", "relu_le"} - set(df.columns)
    if manquantes:
        raise ValueError(f"colonne(s) absente(s) de {chemin} : {', '.join(sorted(manquantes))}")
    if df["article_id"].duplicated().any():
        raise ValueError(f"article_id en double dans {chemin}")
    return df


# --- évaluation -------------------------------------------------------------------------------
def evaluer(dossier, cfg, regles, encodeur, modele=None, version=None, fichier_regles=None):
    """Regroupe la fenêtre figée (avec `modele` du registre, sinon avec `cfg`), journalise un run MLflow et
    juge le résultat. Renvoie le rapport."""
    dossier = Path(dossier)
    fenetre = dossier / regles["echantillon"]["fenetre"]
    annotations = dossier / regles["echantillon"]["annotations"]
    df = data.lire_articles(fenetre)
    relus = lire_annotations(annotations)
    inconnus = set(relus["article_id"]) - set(df["id"])
    if inconnus:
        raise ValueError(f"{len(inconnus)} article(s) annoté(s) absent(s) de la fenêtre figée")
    # une ligne n'est relue que si le verdict (evenement) et le nom de la personne qui relit sont remplis
    relus = relus[(relus["evenement"].str.strip() != "") & (relus["relecteur"].str.strip() != "")]

    vecteurs, _ = embeddings.vectoriser(df, encodeur, embeddings.SansCache())
    labels = registre.predire(modele, vecteurs) if modele else cluster.regrouper(vecteurs, cfg["regroupement"])
    res = analyse.analyser(df, vecteurs, cfg, labels)
    mesures = {"part_bruit": res["mesures"]["part_bruit"],
               "part_theme_max": seuils.part_theme_max(res["mesures"]["taille_max"], len(df)),
               "stabilite": stabilite(lambda _, v: cluster.regrouper(v, cfg["regroupement"]), list(df["texte"]),
                                      vecteurs, labels, regles["stabilite"]["tirages"],
                                      regles["stabilite"]["part_gardee"])}
    # entrées, prédiction du modèle, verdict du relecteur et son nom
    predictions = pd.Series(labels, index=df["id"])
    table = relus[["article_id"]].merge(df[["id", "source", "titre", "extrait"]], left_on="article_id",
                                        right_on="id").drop(columns="id")
    table["prediction"] = predictions.loc[table["article_id"]].to_numpy()
    table = table.merge(relus[["article_id", "evenement", "relecteur", "relu_le"]], on="article_id")
    relecteurs = sorted(set(relus["relecteur"].str.strip()))

    mlflow.set_experiment(EXPERIENCE)
    with mlflow.start_run(run_name=f"evaluation-{version or 'proposee'}") as run:
        mlflow.log_params({**suivi.aplatir(cfg), "modele_embeddings": encodeur.cle,
                           "hash_fenetre": data.empreinte(df)})
        for chemin in (Path(fichier_regles or C.EVALUATION_FILE), fenetre, annotations):
            mlflow.log_artifact(str(chemin))
        if len(table):
            mlflow.log_table(table, "echantillon_relu.json")
        if len(table) >= regles["echantillon"]["relus_min"]:
            resultat = mlflow.models.evaluate(
                data=table[["prediction", "evenement"]], predictions="prediction", targets="evenement",
                extra_metrics=[_metrique("precision_paires", 0), _metrique("rappel_paires", 1)])
            mesures.update({k: resultat.metrics[k] for k in ("precision_paires", "rappel_paires")})
        mlflow.log_metrics({k: float(v) for k, v in mesures.items() if not np.isnan(v)})
        criteres = seuils.juger(mesures, regles["seuils"])
        rapport = {"verdict": seuils.verdict(criteres), "criteres": criteres, "run_id": run.info.run_id,
                   "version": version, "modele": encodeur.cle, "parametres": cfg,
                   "echantillon": {"nb_articles": len(df), "nb_relus": len(table),
                                   "relus_min": regles["echantillon"]["relus_min"], "relecteurs": relecteurs}}
        mlflow.set_tags({"verdict": rapport["verdict"], "nb_relus": len(table), "relecteurs": ", ".join(relecteurs),
                         "version_modele": version or ""})
        mlflow.log_dict(rapport, "rapport.json")
    if version:
        client = MlflowClient()
        client.set_model_version_tag(C.MODELE_NOM, version, "evaluation", rapport["verdict"])
        client.set_model_version_tag(C.MODELE_NOM, version, "evaluation_run_id", rapport["run_id"])
    return rapport


def main(argv=None):
    ap = argparse.ArgumentParser(description="Évalue le regroupement sur l'échantillon relu.")
    commandes = ap.add_subparsers(dest="commande", required=True)
    p = commandes.add_parser("preparer", help="figer une fenêtre et créer le CSV à relire")
    p.add_argument("--entree", required=True, help="entree.parquet d'un run")
    p.add_argument("--taille", type=int, default=250, help="nombre d'articles à relire")
    p.add_argument("--forcer", action="store_true", help="remplacer un échantillon existant")
    e = commandes.add_parser("evaluer", help="mesurer et comparer aux seuils")
    e.add_argument("--version", help="version du registre (numéro, champion, candidat) ; défaut : clustering.yaml")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console ou redirection Windows

    regles = yaml.safe_load(Path(C.EVALUATION_FILE).read_text(encoding="utf-8"))
    cfg, modele, version = None, None, None
    if args.commande == "evaluer" and args.version:
        try:
            version = registre.numero(args.version)
        except ValueError as ex:
            print(f"Refusé : {ex}", file=sys.stderr)
            return 1
        modele = registre.charger_version(version)
        cfg = registre.contenu(modele)["parametres"]
    cfg = cfg or C.charger()
    encodeur = embeddings.Encodeur(cfg["embedding"]["modele"])
    if args.commande == "preparer":
        total, a_relire = preparer(args.entree, C.EVAL_DIR, cfg, regles, encodeur, args.taille, args.forcer)
        print(f"Fenêtre figée : {total} articles. À relire : {a_relire} -> "
              f"{Path(C.EVAL_DIR) / regles['echantillon']['annotations']}")
        return 0

    rapport = evaluer(C.EVAL_DIR, cfg, regles, encodeur, modele, version)
    echantillon = rapport["echantillon"]
    print(f"Fenêtre : {echantillon['nb_articles']} articles · relus : {echantillon['nb_relus']} "
          f"(minimum {echantillon['relus_min']})")
    for c in rapport["criteres"]:
        valeur = "-" if c["valeur"] is None else f"{c['valeur']:.3f}"
        bornes = " ".join(f"{nom} {c[nom]}" for nom in ("min", "max") if c[nom] is not None)
        print(f"  {c['critere']:<18} {valeur:>7}   {bornes:<20} {c['statut']}")
    print(f"Verdict : {rapport['verdict']}\nRun MLflow : {rapport['run_id']}")
    return CODES[rapport["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
