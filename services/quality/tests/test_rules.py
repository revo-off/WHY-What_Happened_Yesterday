from datetime import timedelta

import pandas as pd
import pytest

from src import rules
from src.rules import REGLES_LIGNE, EXEMPLE_T0, ligne_saine


@pytest.mark.parametrize("regle", REGLES_LIGNE, ids=lambda r: r["id"])
def test_chaque_regle_touche_son_exemple_et_pas_une_ligne_saine(regle):
    assert regle["test"](ligne_saine(**regle["exemple"]))
    assert not regle["test"](ligne_saine())


@pytest.mark.parametrize("titre", [
    "Concours de la fonction publique : les résultats publiés",
    "Le programme du gouvernement présenté mardi",
    "Le Loto : la cagnotte atteint 20 millions d'euros",
    "« Il fait le pronostic que Le Pen va gagner » : Sarkozy",   # « va gagner » != « à gagner »
    "Il passe la soirée à la télé ce que personne ne savait",
])
def test_faux_positifs_connus_ne_sont_pas_rejetes(titre):
    assert not any(r["test"](ligne_saine(titre=titre)) for r in REGLES_LIGNE)


def test_date_dans_la_tolerance_n_est_pas_future():
    assert not rules.date_future(ligne_saine(publie_utc=EXEMPLE_T0 + timedelta(hours=1, minutes=5)))
    assert rules.date_future(ligne_saine(publie_utc=EXEMPLE_T0 + timedelta(hours=1, minutes=30)))


def test_ids_uniques_et_documentation_complete():
    assert len(rules.IDS) == len(set(rules.IDS)) == 11
    doc = rules.doc_regles()
    assert list(doc["règle"]) == rules.IDS
    assert doc[["nom", "écarte", "pourquoi", "exemple"]].notna().all().all()


def _t(minutes):
    return EXEMPLE_T0 + timedelta(minutes=minutes)


def test_appliquer_regles_sur_une_fixture():
    fx = pd.DataFrame([
        {"id": "a", "source": "s1", **ligne_saine(titre="Le Parlement adopte le budget 2027 après un long débat", publie_utc=_t(0))},
        {"id": "b", "source": "s1", **ligne_saine(titre="Publi-reportage : la nouvelle gamme", publie_utc=_t(0))},
        {"id": "c", "source": "s1", **ligne_saine(titre="Le Parlement adopte le budget 2027, après un long débat !", publie_utc=_t(10))},
        {"id": "d", "source": "s1", **ligne_saine(titre="Mort de l'acteur Jean Dupont à 82 ans", publie_utc=_t(0))},
        {"id": "e", "source": "s2", **ligne_saine(titre="Mort de l'acteur Jean Dupont à 82 ans", publie_utc=_t(5))},
        {"id": "f", "source": "s3", **ligne_saine(titre="Mort de l'acteur Jean Dupont à 82 ans", publie_utc=_t(10))},
        {"id": "g", "source": "s2", **ligne_saine(titre="Le Parlement adopte le budget 2027 après un long débat au Sénat", publie_utc=_t(20))},
        {"id": "h", "source": "s2", **ligne_saine(titre="", publie_utc=_t(0))},
    ])

    res, touches = rules.appliquer_regles(fx)

    obtenu = {i: (r if isinstance(r, str) else None) for i, r in zip(res["id"], res["regle"])}
    assert obtenu == {"a": None, "b": "R01_publi", "c": "R09_doublon_exact", "d": None, "e": "R10_agence_reprise",
                      "f": "R10_agence_reprise", "g": "R11_doublon_approx", "h": "R05_titre_vide"}
    assert res.set_index("id").loc["g", "doublon_de"] == "a"      # on sait quel item a été gardé à sa place
    assert res.set_index("id").loc["c", "doublon_de"] == "a"
    assert touches.loc[1, "R01_publi"] and not touches.loc[0, "R01_publi"]


def test_une_regle_masquee_est_comptee_comme_touchee():
    # titre vide ET publi : R05 passe avant R01, mais R01 aurait aussi touché (extrait sponsorisé)
    fx = pd.DataFrame([{"id": "x", "source": "s", **ligne_saine(titre="", resume="[ARTICLE SPONSORISE]")}])
    res, touches = rules.appliquer_regles(fx)
    assert res.loc[0, "regle"] == "R05_titre_vide"
    assert touches.loc[0, "R01_publi"]
