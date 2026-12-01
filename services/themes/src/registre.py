"""Versions du modèle dans le Model Registry de MLflow. Alias : champion (en service), precedent, candidat.

    python -m src.registre courante                     # quelle version tourne, avec quels paramètres
    python -m src.registre liste                        # toutes les versions
    python -m src.registre promouvoir 2 --par "Nom"     # la version 2 devient champion
    python -m src.registre retour --par "Nom"           # le champion redevient la version précédente

Une candidate se crée avec un run : python -m src.job --candidat (paramètres de config/clustering.yaml).
"""
import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from importlib.metadata import version as version_paquet
from pathlib import Path

import mlflow
import pandas as pd
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

from . import config as C

ABSENT = {"RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE"}  # modèle ou alias qui n'existe pas encore
DESCRIPTION_MAX = 5000  # taille de la colonne « description » de la base MLflow


def version_de(alias="champion"):
    """La version qui porte cet alias, ou None. Une panne du serveur MLflow remonte en exception."""
    try:
        return MlflowClient().get_model_version_by_alias(C.MODELE_NOM, alias)
    except MlflowException as ex:
        if ex.error_code in ABSENT:
            return None
        raise


def numero(version_ou_alias):
    """« 3 » reste « 3 » ; « candidat », « champion » ou « precedent » deviennent un numéro. ValueError sinon."""
    texte = str(version_ou_alias)
    if texte.isdigit():
        return texte
    trouvee = version_de(texte)
    if trouvee is None:
        raise ValueError(f"aucune version avec l'alias « {texte} »")
    return str(trouvee.version)


def decrire(version_ou_alias, fiche):
    """Recopie la fiche modèle (Markdown) dans la description de la version et la joint à son run."""
    texte = Path(fiche).read_text(encoding="utf-8")
    if len(texte) > DESCRIPTION_MAX:
        raise ValueError(f"fiche de {len(texte)} caractères, le registre en accepte {DESCRIPTION_MAX}")
    client = MlflowClient()
    n = numero(version_ou_alias)
    client.update_model_version(C.MODELE_NOM, n, description=texte)
    client.log_artifact(client.get_model_version(C.MODELE_NOM, n).run_id, str(fiche))
    return n


def charger(alias="champion"):
    """Le modèle désigné par l'alias : le pipeline ne connaît aucun numéro de version."""
    return mlflow.pyfunc.load_model(f"models:/{C.MODELE_NOM}@{alias}")


def charger_version(version):
    return mlflow.pyfunc.load_model(f"models:/{C.MODELE_NOM}/{version}")


def contenu(modele):
    return modele.unwrap_python_model().contenu


def predire(modele, vecteurs):
    """Numéro de thème de chaque vecteur."""
    return modele.predict(pd.DataFrame({"vecteur": list(vecteurs)}))["theme"].to_numpy()


def enregistrer(donnees, tags):
    """Dans le run MLflow actif : journalise le modèle et crée une version. Renvoie son numéro (texte)."""
    with tempfile.TemporaryDirectory() as dossier:
        fichier = Path(dossier) / "version.json"
        fichier.write_text(json.dumps(donnees, ensure_ascii=False), encoding="utf-8")
        info = mlflow.pyfunc.log_model(
            name="modele", python_model=str(Path(__file__).with_name("modele.py")),
            artifacts={"version": str(fichier)}, registered_model_name=C.MODELE_NOM,
            pip_requirements=[f"{p}=={version_paquet(p)}" for p in ("mlflow", "scikit-learn", "numpy", "pandas")])
    numero = str(info.registered_model_version)
    client = MlflowClient()
    for cle, valeur in tags.items():
        client.set_model_version_tag(C.MODELE_NOM, numero, cle, str(valeur))
    return numero


def promouvoir(version, par_qui, forcer=False):
    """Donne l'alias champion à `version` ; l'ancien champion prend l'alias precedent.

    Refusée sans `forcer` si le run de la version n'est pas « valide » ou si son évaluation a échoué.
    """
    if not par_qui or not par_qui.strip():
        raise ValueError("le nom de la personne qui promeut est obligatoire")
    client = MlflowClient()
    try:
        cible = client.get_model_version(C.MODELE_NOM, str(version))
    except MlflowException as ex:
        if ex.error_code in ABSENT:
            raise ValueError(f"version inconnue : {version}") from ex
        raise
    actuelle = version_de("champion")
    if actuelle and str(actuelle.version) == str(version):
        raise ValueError(f"la version {version} est déjà en service")
    if not forcer and cible.tags.get("verdict") != "valide":
        raise ValueError(f"le run de la version {version} est « {cible.tags.get('verdict')} », pas « valide » "
                         "(--forcer pour passer outre)")
    if not forcer and cible.tags.get("evaluation") == "echec":
        raise ValueError(f"l'évaluation de la version {version} a échoué (--forcer pour passer outre)")
    maintenant = datetime.now(timezone.utc)
    if actuelle:
        client.set_registered_model_alias(C.MODELE_NOM, "precedent", actuelle.version)
    client.set_registered_model_alias(C.MODELE_NOM, "champion", str(version))
    candidate = version_de("candidat")
    if candidate and str(candidate.version) == str(version):
        client.delete_registered_model_alias(C.MODELE_NOM, "candidat")
    for cle, valeur in (("promue_le", maintenant.isoformat(timespec="seconds")), ("par_qui", par_qui.strip()),
                        (f"promotion_{maintenant:%Y%m%dT%H%M%S%f}", par_qui.strip())):  # une trace par promotion
        client.set_model_version_tag(C.MODELE_NOM, str(version), cle, valeur)


def retour(par_qui):
    """Remet en service la version précédente. Renvoie son numéro."""
    precedente = version_de("precedent")
    if precedente is None:
        raise ValueError("aucune version précédente à remettre en service")
    promouvoir(precedente.version, par_qui, forcer=True)  # elle a déjà été en service
    return str(precedente.version)


def _fiche(v):
    return {"version": str(v.version), "alias": sorted(v.aliases), "promue_le": v.tags.get("promue_le"),
            "par_qui": v.tags.get("par_qui"), "verdict": v.tags.get("verdict"),
            "evaluation": v.tags.get("evaluation"), "run_id": v.run_id}


def courante():
    """La version en service et ses paramètres, ou None."""
    v = version_de("champion")
    if v is None:
        return None
    donnees = contenu(charger_version(v.version))
    return {**_fiche(v), "modele": donnees["modele"], "parametres": donnees["parametres"]}


def liste():
    client = MlflowClient()
    trouvees = client.search_model_versions(f"name='{C.MODELE_NOM}'")
    return [_fiche(client.get_model_version(C.MODELE_NOM, v.version))
            for v in sorted(trouvees, key=lambda v: int(v.version))]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Versions du modèle (MLflow Model Registry).")
    commandes = ap.add_subparsers(dest="commande", required=True)
    commandes.add_parser("courante", help="version en service et ses paramètres")
    commandes.add_parser("liste", help="toutes les versions")
    p = commandes.add_parser("promouvoir", help="mettre une version en service")
    p.add_argument("version")
    p.add_argument("--par", required=True, help="qui promeut")
    p.add_argument("--forcer", action="store_true", help="promouvoir une version non validée")
    r = commandes.add_parser("retour", help="revenir à la version précédente")
    r.add_argument("--par", required=True, help="qui décide le retour")
    d = commandes.add_parser("decrire", help="joindre la fiche modèle à une version")
    d.add_argument("version")
    d.add_argument("--fiche", required=True, help="fichier Markdown")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        if args.commande == "promouvoir":
            promouvoir(args.version, args.par, args.forcer)
        elif args.commande == "retour":
            retour(args.par)
        elif args.commande == "decrire":
            decrire(args.version, args.fiche)
    except ValueError as ex:
        print(f"Refusé : {ex}", file=sys.stderr)
        return 1
    resultat = liste() if args.commande == "liste" else courante()
    print(json.dumps(resultat, ensure_ascii=False, indent=2) if resultat else "Aucune version en service.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
