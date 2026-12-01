"""Titres et descriptions de thèmes : fonctions pures, sans modèle ni base. Les titres d'articles sont de vrais titres figés."""
import numpy as np
import pandas as pd
import pytest

from src import titres as T

WAGON = [
    "Affaire Marion Wagon : des \"fouilles ciblées\" chez un agriculteur sont menées près d'Agen",
    "DIRECT. Disparition de Marion Wagon : les recherches ont repris ce mardi matin",
    "Disparition de Marion Wagon: les fouilles dans une propriété isolée près d'Agen vont durer « plusieurs jours »",
    "Des fouilles sont en cours dans l'enquête sur la disparition de Marion Wagon en 1996 à Agen",
    "REPORTAGE. Affaire Marion Wagon : « Je n'ai jamais été à l'aise en sa présence »",
]
UKRAINE = [
    "DIRECT. Guerre en Ukraine : Volodymyr Zelensky met en garde contre une attaque russe imminente contre Kiev",
    "Guerre en Ukraine : Volodymyr Zelensky discute de garanties de sécurité avec le chef des forces américaines",
    "« Un coup de poignard dans le dos » : Meloni recadre Zelensky après l'attaque de navires russes en Libye",
    "EN DIRECT, guerre en Ukraine : des missiles de croisière tirés par des bombardiers russes",
    "Guerre en Ukraine : une frappe russe contre un immeuble à Dnipro fait un mort et deux blessés",
]
DIVERS = [  # un « thème » fourre-tout : aucun groupe de mots commun
    "VIH : faute de vaccin, l'enjeu des prophylaxies longue durée",
    "Grippe : 500 000 vaccinations en moins chez les plus de 65 ans",
    "Emploi : presque tous les Français sont concernés par le chômage durant leur vie professionnelle",
    "Crise dans les centres anticancéreux : pourquoi c'était évitable",
    "Obésité : derrière la ruée sur les nouveaux médicaments, des détournements préoccupants",
]
BRUIT = ["Le prix de l'essence repart à la hausse", "Rugby : le XV de France bat l'Afrique du Sud",
         "Une nouvelle recette de soupe au potiron", "La NASA veut prolonger la vie du télescope Hubble"]


def monde(*groupes):
    """DataFrame + labels (+ bruit = -1) + vecteurs : un axe par thème, donc le médoïde est un article du thème."""
    lignes, labels = [], []
    for c, (titres, source) in enumerate(groupes):
        for k, t in enumerate(titres):
            lignes.append({"titre": t, "source": source if isinstance(source, str) else source[k % len(source)],
                           "publie_le": pd.Timestamp("2026-11-30T08:00:00Z") + pd.Timedelta(17 * len(lignes), unit="min"),
                           "heure_connue": True})
            labels.append(c)
    for t in BRUIT:
        lignes.append({"titre": t, "source": "x", "publie_le": pd.Timestamp("2026-11-30T09:00:00Z"), "heure_connue": True})
        labels.append(-1)
    vecteurs = np.zeros((len(lignes), len(groupes) + 1))
    for i, c in enumerate(labels):
        vecteurs[i, c if c >= 0 else len(groupes)] = 1.0
    return pd.DataFrame(lignes), np.array(labels), vecteurs


# --- nettoyage ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("brut, attendu", [
    ("DIRECT. Disparition de Marion Wagon", "Disparition de Marion Wagon"),
    ("EN DIRECT - Reportage : Guerre en Ukraine", "Guerre en Ukraine"),
    ("EN DIRECT, guerre en Ukraine : explosions", "Guerre en Ukraine : explosions"),
    ("INFOGRAPHIES. Législatives en Espagne", "Législatives en Espagne"),
    ("« Un coup de poignard » : Meloni recadre Zelensky", "Un coup de poignard : Meloni recadre Zelensky"),
    ("Il vaut mieux ne pas s’ingérer » , dit Macron", "Il vaut mieux ne pas s'ingérer, dit Macron"),
    ("Fouilles près d'Agen… Suivez les dernières infos ce lundi 30 novembre", "Fouilles près d'Agen"),
    ("Un titre normal (vidéo)", "Un titre normal"),
    (None, ""),
])
def test_nettoyer_titre(brut, attendu):
    assert T.nettoyer_titre(brut) == attendu


def test_nettoyer_ne_coupe_pas_un_mot_qui_ressemble_a_un_prefixe():
    assert T.nettoyer_titre("Directeur de la police : démission") == "Directeur de la police : démission"
    assert T.nettoyer_titre("Live Nation rachète un festival") == "Live Nation rachète un festival"


def test_tronquer_a_la_limite_d_un_mot():
    assert T.tronquer("court", 70) == "court"
    t = T.tronquer("un très long titre qui dépasse largement la limite fixée", 30)
    assert len(t) <= 30 and t.endswith("…") and " " not in t[-2:]


# --- groupes de mots ---------------------------------------------------------------------------------------------------

def test_analyser_noms_propres_et_expressions():
    g = T.analyser("Léon Marchand vise l'or en petit bassin à Pékin")
    assert g[("leon", "marchand")] == ("Léon Marchand", True)             # nom propre de 2 mots
    assert g[("petit", "bassin")][1] is False                              # expression, pas un nom propre
    assert ("pekin",) in g and g[("pekin",)][1] is True                    # majuscule qui n'ouvre pas le titre
    assert ("l", "or") not in g and ("or",) not in g and ("en",) not in g  # mots vides / trop courts
    assert g[("leon",)][1] is False                                        # prénom qui ouvre le titre : pas un indice


def test_un_groupe_ne_franchit_pas_la_ponctuation():
    g = T.analyser("Attal, Lisnard et Retailleau : A quoi faut-il s'attendre ?")
    assert ("attal", "lisnard") not in g                                   # virgule
    assert ("retailleau", "a") not in g                                    # deux-points
    assert ("lisnard",) in g


def test_majuscule_apres_deux_points_n_est_pas_un_nom_propre():
    assert T.analyser("Politique : Grève dans les transports")[("greve",)][1] is False
    assert T.analyser("Politique : grève et Paris")[("paris",)][1] is True


def test_liaison_entre_majuscules():
    g = T.analyser("Match en Afrique du Sud contre Marine Le Pen")
    assert ("afrique", "du", "sud") in g and ("marine", "le", "pen") in g


# --- titre d'un thème --------------------------------------------------------------------------------------------------

def fiches(*groupes, mots=None):
    df, labels, v = monde(*groupes)
    mots = mots or {c: {"mots_cles": ["a", "b", "c", "d", "e", "f"]} for c in range(len(groupes))}
    return T.habiller(df, labels, v, mots, {"s": "Source S", "t": "Source T"})


def test_nom_propre_complet_suffit():
    f = fiches((WAGON, "s"), (UKRAINE, "t"))
    assert f[0]["titre"] == "Marion Wagon" and f[0]["titre_methode"] == "groupe" and not f[0]["mixte"]
    assert f[0]["coherence"] == 1.0


def test_expression_completee_par_un_second_groupe():
    f = fiches((WAGON, "s"), (UKRAINE, "t"))
    assert f[1]["titre"].startswith("Guerre en Ukraine") and " · " in f[1]["titre"]  # pas de nom propre complet : 2 groupes


def test_theme_sans_groupe_commun_est_mixte_avec_repli():
    f = fiches((WAGON, "s"), (DIVERS, "t"))
    assert f[1]["titre_methode"] == "repli" and f[1]["mixte"] and f[1]["coherence"] == 0.0
    assert f[1]["titre"] in {T.tronquer(T.nettoyer_titre(t), 70) for t in DIVERS}
    assert f[1]["description"].startswith("Sujets variés, par exemple : « ")


def test_theme_a_peine_couvert_garde_son_titre_mais_est_mixte():
    # « traitements » n'est que dans 2 articles sur 5 : assez pour titrer (40 %), pas pour être cohérent (< 50 %)
    mixte = [DIVERS[0].replace("prophylaxies longue durée", "traitements préventifs"),
             DIVERS[4].replace("médicaments", "traitements"), *DIVERS[1:4]]
    f = fiches((WAGON, "s"), (mixte, "t"))[1]
    assert f["titre_methode"] == "groupe" and f["titre"] == "Traitements"
    assert f["coherence"] == 0.4 and f["mixte"]


def test_titre_court_et_sans_caractere_casse():
    for f in fiches((WAGON, "s"), (UKRAINE, "t"), (DIVERS, "s")).values():
        assert 0 < len(f["titre"]) <= 70 and "�" not in f["titre"] + f["description"]


def test_resultat_deterministe():
    a, b = fiches((WAGON, "s"), (UKRAINE, "t")), fiches((WAGON, "s"), (UKRAINE, "t"))
    assert a == b


def test_le_second_groupe_n_est_pas_une_variante_du_premier():
    nucleaire = ["Le nucléaire français en crise", "Nucléaires : la filière inquiète", "Des réacteurs nucléaires à l'arrêt",
                 "Énergie nucléaire : le point", "Nucléaire : EDF alerte"]
    titre = fiches((nucleaire, "s"), (UKRAINE, "t"))[0]["titre"]
    assert titre.casefold().count("nucléaire") <= 1, titre


def test_deux_themes_n_ont_jamais_le_meme_titre():
    # deux fois les mêmes titres = deux thèmes au titre identique ; le plus petit reçoit un second groupe ou un numéro
    f = fiches((WAGON, "s"), (WAGON[:4], "t"))
    assert f[0]["titre"] != f[1]["titre"] and f[0]["titre"] == "Marion Wagon"


def test_groupe_precis_au_theme_plutot_que_generique():
    # « guerre » apparaît partout dans le corpus : l'identifiant d'un thème doit être ce qui le distingue
    df, labels, v = monde((WAGON, "s"), (UKRAINE, "t"))
    df.loc[df.index[-1], "titre"] = "Guerre des prix dans la grande distribution"
    df.loc[df.index[-2], "titre"] = "Guerre commerciale entre Washington et Pékin"
    assert "Marion Wagon" in T.habiller(df, labels, v, {0: {"mots_cles": []}, 1: {"mots_cles": []}})[0]["titre"]


# --- médoïde, horaires, description ------------------------------------------------------------------------------------

def test_medoide_est_l_article_le_plus_central():
    v = np.array([[1, 0], [0.9, 0.436], [0.8, 0.6], [0, 1.0]])
    v = v / np.linalg.norm(v, axis=1, keepdims=True)
    assert T.medoide(v) in (1, 2) and T.medoide(v[:1]) == 0


def test_horaires():
    t = lambda s: pd.Timestamp(s)  # noqa: E731
    assert T.horaires([t("2026-11-30T06:12:00Z"), t("2026-11-30T20:40:00Z")], [True, True], "Europe/Paris") == \
        "le 30/11 entre 07 h 12 et 21 h 40"
    assert T.horaires([t("2026-11-30T21:30:00Z"), t("2026-12-01T06:05:00Z")], [True, True], "Europe/Paris") == \
        "entre le 30/11 à 22 h 30 et le 01/12 à 07 h 05"
    assert T.horaires([t("2026-11-30T09:00:00Z")], [True], "Europe/Paris") == "le 30/11 vers 10 h 00"
    # une date lue dans un lien (jour seul, minuit) ne compte pas comme une heure
    assert T.horaires([t("2026-11-30T00:00:00Z"), t("2026-11-30T09:00:00Z")], [False, True], "Europe/Paris") == \
        "le 30/11 vers 10 h 00"
    assert T.horaires([t("2026-11-30T00:00:00Z")], [False], "Europe/Paris") == ""


def test_description_trois_phrases_a_gabarit_fixe():
    f = fiches((WAGON, ["s", "t"]), (UKRAINE, "t"), mots={0: {"mots_cles": ["wagon", "marion", "fouilles", "agen", "x", "y"]},
                                                           1: {"mots_cles": ["ukraine"]}})
    d = f[0]["description"]
    assert d.startswith(("Disparition de Marion Wagon", "Affaire Marion Wagon", "Des fouilles"))   # 1. le fait (médoïde)
    assert "5 articles dans 2 sources (Source S, Source T), publiés le 30/11 entre 09 h 00 et 10 h 08." in d       # 2. l'ampleur
    assert d.endswith("Mots-clés : wagon, marion, fouilles, agen, x.")                              # 3. cinq mots-clés
    assert "1 source (Source T)" not in d and "1 article" not in d
    assert "1 source (Source T)" in f[1]["description"] or "5 articles dans 1 source" in f[1]["description"]


def test_description_pluriels_et_sources_tronquees():
    df, labels, v = monde((WAGON, ["a", "b", "c", "d", "e", "f"]), (UKRAINE, "t"))
    d = T.habiller(df, labels, v, {0: {"mots_cles": []}, 1: {"mots_cles": []}})[0]["description"]
    assert "5 articles dans 5 sources (a, b, c, d, …)" in d and "Mots-clés" not in d


def test_sans_nom_de_source_on_affiche_l_identifiant():
    df, labels, v = monde((WAGON, "lemonde"), (UKRAINE, "t"))
    assert "(lemonde)" in T.habiller(df, labels, v, {0: {"mots_cles": []}, 1: {"mots_cles": []}})[0]["description"]
