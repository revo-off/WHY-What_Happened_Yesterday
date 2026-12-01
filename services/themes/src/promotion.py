"""Promotion déclenchée par la CI : évaluer une version et ne la mettre en service que si tous les seuils passent.

    python -m src.promotion candidat --par "ci:login"

Code de sortie : 0 la version devient champion, 1 refus (seuil franchi, évaluation incomplète, version non valide).
Le retour arrière est python -m src.registre retour --par "Nom".
"""
import argparse
import sys
from pathlib import Path

import yaml

from . import config as C
from . import embeddings, evaluation, registre


def promouvoir_si_reussie(version, par_qui, dossier, regles, encodeur):
    """Évalue la version sur l'échantillon relu, puis lui donne l'alias champion si le verdict est « reussi ».
    Renvoie (numéro, rapport). Lève ValueError sans rien promouvoir sinon."""
    numero = registre.numero(version)
    modele = registre.charger_version(numero)
    donnees = registre.contenu(modele)
    if encodeur.cle != donnees["modele"]:
        raise ValueError(f"embeddings chargés « {encodeur.cle} » différents de ceux de la version {numero} "
                         f"« {donnees['modele']} »")
    rapport = evaluation.evaluer(dossier, donnees["parametres"], regles, encodeur, modele, numero)
    if rapport["verdict"] != "reussi":
        rates = ", ".join(f"{c['critere']} {c['statut']}" for c in rapport["criteres"] if c["statut"] != "ok")
        raise ValueError(f"évaluation « {rapport['verdict']} » ({rates}), run MLflow {rapport['run_id']} : "
                         f"la version {numero} n'est pas promue")
    registre.promouvoir(numero, par_qui)
    return numero, rapport


def main(argv=None):
    ap = argparse.ArgumentParser(description="Promeut une version si son évaluation passe les seuils.")
    ap.add_argument("version", help="numéro ou alias (candidat)")
    ap.add_argument("--par", required=True, help="qui déclenche la promotion")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    regles = yaml.safe_load(Path(C.EVALUATION_FILE).read_text(encoding="utf-8"))
    try:
        numero = registre.numero(args.version)
        modele = registre.contenu(registre.charger_version(numero))["parametres"]["embedding"]["modele"]
        numero, rapport = promouvoir_si_reussie(numero, args.par, C.EVAL_DIR, regles, embeddings.Encodeur(modele))
    except ValueError as ex:
        print(f"Refusé : {ex}", file=sys.stderr)
        return 1
    print(f"Version {numero} promue champion (évaluation réussie, run MLflow {rapport['run_id']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
