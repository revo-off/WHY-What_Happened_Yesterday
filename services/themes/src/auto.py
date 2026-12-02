"""Après un run réussi : si la configuration a changé, créer une nouvelle version, l'évaluer et ne la mettre en
service que si elle passe tous les seuils et fait mieux que le champion.

La configuration est faite des paramètres de clustering.yaml, des poids d'embeddings et du code. Les articles n'en
font pas partie : des thèmes différents d'un run à l'autre ne créent pas de version. Chaque configuration est
jugée une seule fois ; ensuite, la promotion reste possible à la main ou par la CI.
Réglages : section `promotion_auto` de config/evaluation.yaml.
"""
import hashlib
import json
from pathlib import Path

import yaml
from mlflow import MlflowClient

from . import config as C
from . import embeddings, evaluation, job, registre

EMPREINTE = "config_empreinte"  # tag d'une version : la configuration qu'elle représente
DECISION = "decision_auto"      # tag d'une version : ce qui a été décidé, et pourquoi
PAR = "promotion automatique"


def empreinte(parametres, modele, code):
    texte = json.dumps({"parametres": parametres, "modele": modele, "code": code}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()[:12]


def f1(rapport):
    """Moyenne harmonique de la précision et du rappel par paires ; None si l'un des deux n'est pas mesuré."""
    valeurs = {c["critere"]: c["valeur"] for c in rapport["criteres"]}
    p, r = valeurs.get("precision_paires"), valeurs.get("rappel_paires")
    if p is None or r is None:
        return None
    return 2 * p * r / (p + r) if p + r else 0.0


def comparer(candidate, champion, marge):
    """(promouvoir ?, raison) à partir des deux rapports d'évaluation. `champion` : None s'il n'a pas été évalué."""
    if candidate["verdict"] != "reussi":
        return False, f"évaluation « {candidate['verdict']} »"
    if champion["verdict"] != "reussi":
        return True, f"passe tous les seuils, contrairement au champion (« {champion['verdict']} »)"
    nouveau, ancien = f1(candidate), f1(champion)
    if nouveau is None or ancien is None:
        return False, "F1 non mesuré : comparaison impossible"
    if nouveau >= ancien + marge:
        return True, f"F1 {nouveau:.3f} contre {ancien:.3f}"
    return False, f"pas meilleure que le champion : F1 {nouveau:.3f} contre {ancien:.3f} (marge {marge})"


def _evaluer(modele, regles, encodeur, version=None):
    return evaluation.evaluer(C.EVAL_DIR, registre.contenu(modele)["parametres"], regles, encodeur, modele, version)


def proposer(nb_articles, code, encodeur=None, lancer=None):
    """Renvoie {"version", "promue", "raison"} si une version vient d'être jugée, None s'il n'y avait rien à faire."""
    regles = yaml.safe_load(Path(C.EVALUATION_FILE).read_text(encoding="utf-8"))
    reglages = regles.get("promotion_auto") or {}
    champion = registre.version_de("champion")
    if not reglages.get("active") or champion is None:
        return None
    cfg = C.charger()
    encodeur = encodeur or embeddings.Encodeur(cfg["embedding"]["modele"])
    marque = empreinte(cfg, encodeur.cle, code)
    client = MlflowClient()
    connues = [v for v in client.search_model_versions(f"name='{C.MODELE_NOM}'") if v.tags.get(EMPREINTE) == marque]
    if any(DECISION in v.tags or str(v.version) == str(champion.version) for v in connues):
        return None

    modele_champion = registre.charger_version(champion.version)
    en_service = registre.contenu(modele_champion)
    if connues:  # version créée mais pas encore jugée : l'évaluation avait échoué en route
        numero = str(max(int(v.version) for v in connues))
    else:
        # un champion sans empreinte (amorçage, promotion manuelle) de mêmes paramètres : on la lui attribue
        if EMPREINTE not in champion.tags and (en_service["parametres"], en_service["modele"]) == (cfg, encodeur.cle):
            client.set_model_version_tag(C.MODELE_NOM, str(champion.version), EMPREINTE, marque)
            return None
        if nb_articles < regles["controle_run"]["min_articles"]:
            return None  # fenêtre trop petite pour juger la candidate : on attend un prochain run
        essai = (lancer or job.executer)(candidat=True, encodeur=encodeur)
        if not essai["ok"]:
            raise RuntimeError(f"le run de la candidate a échoué : {essai.get('erreur')}")
        numero = str(essai["version"])
        client.set_model_version_tag(C.MODELE_NOM, numero, EMPREINTE, marque)

    verdict_run = client.get_model_version(C.MODELE_NOM, numero).tags.get("verdict")
    candidate = _evaluer(registre.charger_version(numero), regles, encodeur, numero)
    reference = None
    if verdict_run == "valide" and candidate["verdict"] == "reussi":
        # même échantillon, mêmes règles ; sans numéro de version : les tags du champion ne sont pas modifiés
        autre = encodeur
        if en_service["modele"] != encodeur.cle:
            autre = embeddings.Encodeur(en_service["parametres"]["embedding"]["modele"])
            if autre.cle != en_service["modele"]:
                raise RuntimeError(f"embeddings du champion indisponibles : « {en_service['modele']} »")
        reference = _evaluer(modele_champion, regles, autre)
    if verdict_run != "valide":
        promue, raison = False, f"run de la candidate « {verdict_run} »"
    else:
        promue, raison = comparer(candidate, reference, reglages.get("marge_f1", 0.0))
    if promue:
        registre.promouvoir(numero, PAR)
    client.set_model_version_tag(C.MODELE_NOM, numero, DECISION, f"{'promue' if promue else 'non promue'} : {raison}")
    return {"version": numero, "promue": promue, "raison": raison}


def apres_run(sortie, **options):
    """Appelé après un run normal. Un échec ici est journalisé et n'annule pas le run, déjà publié."""
    if not sortie.get("ok"):
        return sortie
    try:
        decision = proposer(sortie["nb_articles"], job.versions()["code_sha256"], **options)
    except Exception as ex:  # noqa: BLE001
        job.log(evt="themes_promotion_erreur", niveau="ERROR", erreur=f"{type(ex).__name__}: {ex}")
        return sortie
    if decision is None:
        return sortie
    job.log(evt="themes_promotion", **decision)
    return {**sortie, "promotion_auto": decision}
