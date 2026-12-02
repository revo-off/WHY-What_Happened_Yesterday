"""Nouvelle version quand la configuration change, promue seulement si elle réussit et fait mieux (MLflow jetable)."""
import pytest
import yaml
from mlflow import MlflowClient

from src import auto, registre
from src import config as C
from tests.test_evaluation import CFG, Jouet
from tests.test_promotion import alias, dossier, inscrire, parametres, relire  # noqa: F401 - dossier : fixture


@pytest.fixture
def pile(dossier, tmp_path, monkeypatch):  # noqa: F811
    """Un champion en service et un clustering.yaml modifiable ; `lancer` imite le run `--candidat`."""
    regles = yaml.safe_load((tmp_path / "evaluation.yaml").read_text(encoding="utf-8"))
    regles.update(promotion_auto={"active": True, "marge_f1": 0.01}, controle_run={"min_articles": 20})
    regles["seuils"]["rappel_paires"] = {"min": 0.5}  # le F1 demande la précision et le rappel
    (tmp_path / "evaluation.yaml").write_text(yaml.safe_dump(regles), encoding="utf-8")
    monkeypatch.setattr(C, "CONFIG_FILE", str(tmp_path / "clustering.yaml"))

    class Pile:
        champion = inscrire(parametres(3))
        verdict_run = "valide"
        essais = 0

        def configurer(self, cfg):
            (tmp_path / "clustering.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

        def lancer(self, candidat, encodeur):
            self.essais += 1
            return {"ok": True, "version": inscrire(C.charger(), verdict=self.verdict_run)}

        def proposer(self, code="a", articles=30):
            return auto.proposer(articles, code, encodeur=Jouet(), lancer=self.lancer)

    p = Pile()
    registre.promouvoir(p.champion, "Alice")
    p.configurer(parametres(3))
    return p


def test_configuration_inchangee_sans_nouvelle_version(pile):
    assert pile.proposer() is None and pile.proposer() is None and pile.essais == 0


def test_candidate_promue_si_elle_passe_les_seuils_et_pas_le_champion(pile, dossier):  # noqa: F811
    relire(dossier, lambda i: i[:-2])
    # un champion à taille 11 ne forme aucun groupe : il échoue
    pile.champion = inscrire(parametres(11))
    registre.promouvoir(pile.champion, "Alice")
    decision = pile.proposer()
    assert decision["promue"] and alias("champion") == decision["version"] and alias("precedent") == pile.champion
    assert pile.proposer() is None and pile.essais == 1


def test_candidate_egale_au_champion_non_promue(pile, dossier):  # noqa: F811
    relire(dossier, lambda i: i[:-2])
    assert pile.proposer() is None  # le champion reçoit son empreinte
    decision = pile.proposer(code="b")  # code modifié, mêmes résultats
    assert not decision["promue"] and "pas meilleure" in decision["raison"] and alias("champion") == pile.champion
    assert "evaluation" not in MlflowClient().get_model_version(C.MODELE_NOM, pile.champion).tags
    assert pile.proposer(code="b") is None and pile.essais == 1  # une configuration n'est jugée qu'une fois


@pytest.mark.parametrize("verdict_run, relu, attendu", [("valide", False, "incomplet"), ("recale", True, "recale")])
def test_candidate_refusee(pile, dossier, verdict_run, relu, attendu):  # noqa: F811
    if relu:
        relire(dossier, lambda i: i[:-2])
    pile.verdict_run = verdict_run
    pile.configurer({**CFG, "regroupement": {**CFG["regroupement"], "min_samples": 1}})
    decision = pile.proposer()
    assert not decision["promue"] and attendu in decision["raison"] and alias("champion") == pile.champion


def test_fenetre_trop_petite_on_attend(pile):
    pile.configurer(parametres(4))
    assert pile.proposer(articles=5) is None and pile.essais == 0


def test_un_echec_n_annule_pas_le_run(pile, monkeypatch):
    monkeypatch.setattr(auto, "proposer", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(auto.job.C, "LOG_FILE", "")
    sortie = {"ok": True, "nb_articles": 30}
    assert auto.apres_run(sortie) == sortie


def test_comparaison_par_f1():
    def rapport(p, r, verdict="reussi"):
        return {"verdict": verdict, "criteres": [{"critere": "precision_paires", "valeur": p},
                                                 {"critere": "rappel_paires", "valeur": r}]}

    assert auto.comparer(rapport(0.9, 0.7), rapport(0.9, 0.6), 0.01)[0]
    assert not auto.comparer(rapport(0.9, 0.601), rapport(0.9, 0.6), 0.01)[0]
    assert not auto.comparer(rapport(0.99, 0.5, "echec"), rapport(0.6, 0.3, "echec"), 0.01)[0]
