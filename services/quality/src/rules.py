"""Règles d'exclusion R01-R11. Chaque règle a un identifiant (le rapport compte par règle), une raison et un exemple.

Un item est rejeté par la PREMIÈRE règle qui le touche (structurelles, puis éditoriales, puis doublons).
On garde aussi, pour chaque règle « ligne », si elle aurait touché l'item même masquée par une autre :
c'est ce qui permet de repérer une règle trop gourmande.
"""
import re
from datetime import timedelta

import pandas as pd

from . import config as C
from .normalize import MOJIBAKE, cle_titre, jaccard, mots

EXEMPLE_T0 = pd.Timestamp("2026-11-30T09:00:00Z")


def ligne_saine(**kw):
    """Une ligne qu'aucune règle ne doit toucher (tests, exemples) ; on surcharge ce qu'on veut."""
    base = {"titre": "Le Parlement adopte le budget", "resume": "Les députés ont voté le texte.",
            "rubrique_txt": "Politique", "lien": "https://exemple.fr/politique/budget",
            "publie_utc": EXEMPLE_T0, "recupere_utc": EXEMPLE_T0 + timedelta(hours=1)}
    return {**base, **kw}


def _txt(r, champ):
    v = r.get(champ)
    return v if isinstance(v, str) else ""


def contient(motif, champs):
    rx = re.compile(motif, re.I)
    return lambda r: any(rx.search(_txt(r, c)) for c in champs)


def date_future(r):
    p, c = r["publie_utc"], r["recupere_utc"]
    if pd.isna(p):
        return False
    ref = c if not pd.isna(c) else pd.Timestamp.now(tz="UTC")
    return p > ref + C.TOLERANCE_FUTUR


CHAMPS = ("titre", "resume", "rubrique_txt", "lien")
CHAMPS_TITRE = ("titre", "rubrique_txt", "lien")

# Ordre d'application : structurelles d'abord, puis éditoriales.
REGLES_LIGNE = [
    {"id": "R05_titre_vide", "nom": "Titre vide",
     "ecarte": "titre absent ou de moins de TITRE_MIN caractères une fois normalisé",
     "pourquoi": "un item sans titre n'est pas exploitable ni republiable",
     "exemple": {"titre": ""}, "affiche": "(titre vide)", "test": lambda r: len(_txt(r, "titre")) < C.TITRE_MIN},
    {"id": "R07_sans_date", "nom": "Date absente ou illisible",
     "ecarte": "publie_le manquant ou impossible à lire",
     "pourquoi": "sans date, on ne peut pas dire si l'article est « d'hier »",
     "exemple": {"publie_utc": pd.NaT}, "affiche": "(ni date dans le flux, ni date dans le lien)", "test": lambda r: pd.isna(r["publie_utc"])},
    {"id": "R06_date_future", "nom": "Date dans le futur",
     "ecarte": "date de publication postérieure de plus de TOLERANCE_FUTUR à l'heure de collecte",
     "pourquoi": "horloge ou flux défaillant : la date ne peut pas être vraie",
     "exemple": {"publie_utc": EXEMPLE_T0 + timedelta(days=3)}, "affiche": "(publié 3 jours après la collecte)",
     "test": date_future},
    {"id": "R08_encodage_casse", "nom": "Encodage cassé non réparable",
     "ecarte": "titre ou extrait contenant encore « Ã© », « â€ » ou « � » après tentative de réparation",
     "pourquoi": "texte illisible ; les cas réparables sont corrigés en amont, pas rejetés",
     "exemple": {"titre": "Ã©conomie : la croissance rÃ©siste"},
     "test": lambda r: bool(MOJIBAKE.search(_txt(r, "titre") + " " + _txt(r, "resume")))},
    {"id": "R01_publi", "nom": "Publi-reportage / contenu partenaire",
     "ecarte": "mentions publi-reportage, contenu partenaire/sponsorisé, brand content",
     "pourquoi": "ce n'est pas de l'information éditoriale",
     "exemple": {"titre": "Publi-reportage : découvrez la nouvelle gamme"},
     "test": contient(r"publi[\s-]?reportage|contenus?[\s-]+(?:partenaires?|sponsoris\w*)|sponsoris\w+"
                      r"|partenariat[\s-]+commercial|brand[\s-]+content|contenu[\s-]+de[\s-]+marque", CHAMPS)},
    {"id": "R02_horoscope", "nom": "Horoscope",
     "ecarte": "horoscope, astrologie, tarot",
     "pourquoi": "rubrique de service, hors du périmètre « ce qui s'est passé hier »",
     "exemple": {"titre": "Horoscope du jour : Bélier, Taureau, Gémeaux"},
     "test": contient(r"horoscope|astrologi\w+|\btarot\b|signes?[\s-]+astro", CHAMPS_TITRE)},
    {"id": "R03_tv", "nom": "Programme TV",
     "ecarte": "programmes TV / télé, « que regarder ce soir », « à la télé ce soir »",
     "pourquoi": "rubrique de service, contenu répétitif",
     "exemple": {"titre": "Programme TV : que regarder ce soir ?"},
     "test": contient(r"programmes?[\s-]+(?:tv|t[ée]l[ée])\b"
                      r"|que[\s-]+regarder[\s-]+(?:ce[\s-]+soir|[àa][\s-]+la[\s-]+t[ée]l[ée])"
                      r"|(?<!\w)[àa][\s-]+la[\s-]+t[ée]l[ée][\s-]+ce[\s-]+soir", CHAMPS_TITRE)},
    {"id": "R04_jeux", "nom": "Jeux et concours",
     "ecarte": "jeu-concours, « gagnez », « à gagner », mots croisés/fléchés, sudoku, quiz",
     "pourquoi": "contenu promotionnel ou ludique, pas de l'information",
     "exemple": {"titre": "Jeu concours : gagnez deux places pour le match"},
     "test": contient(r"jeux?[\s-]+concours|\bgagnez\b|(?<!\w)[àa][\s-]+gagner|tentez[\s-]+(?:votre|de)\b"
                      r"|mots[\s-]+(?:crois[ée]s|fl[ée]ch[ée]s)|\bsudoku\b|\bquiz\b", CHAMPS_TITRE)},
]

REGLES_DOUBLONS = [
    {"id": "R09_doublon_exact", "nom": "Doublon exact",
     "ecarte": "même source, même titre (sans accents ni ponctuation) ; on garde le plus ancien",
     "pourquoi": "le même article republié sous une autre URL gonfle les comptages",
     "exemple": "« Le Parlement adopte le budget » deux fois dans la même source"},
    {"id": "R10_agence_reprise", "nom": "Dépêche d'agence reprise",
     "ecarte": "même titre dans au moins AGENCE_MIN_SOURCES sources ; on garde la première publication",
     "pourquoi": "une dépêche AFP reprise telle quelle par six titres compte six fois",
     "exemple": "« Mort de l'acteur Jean Dupont à 82 ans » dans 3 sources"},
    {"id": "R11_doublon_approx", "nom": "Doublon approximatif",
     "ecarte": "titres à plus de JACCARD_SEUIL de mots communs (Jaccard), à moins de 48 h, d'au moins JACCARD_MIN_MOTS mots",
     "pourquoi": "même titre à deux mots près : reformulation d'une même dépêche",
     "exemple": "« … rénovation des écoles » / « … rénovation des collèges » (Jaccard 0,82)"},
]

IDS = sorted([r["id"] for r in REGLES_LIGNE] + [r["id"] for r in REGLES_DOUBLONS])


def doc_regles():
    """Tableau des règles (nom, ce qu'elle écarte, pourquoi, exemple) — source de docs/qualite.md."""
    return pd.DataFrame(
        [{"règle": r["id"], "nom": r["nom"], "écarte": r["ecarte"], "pourquoi": r["pourquoi"],
          "exemple": r.get("affiche") or (next(iter(r["exemple"].values())) if isinstance(r["exemple"], dict) else r["exemple"])}
         for r in REGLES_LIGNE + REGLES_DOUBLONS]
    ).sort_values("règle").reset_index(drop=True)


def doublons_approx(items):
    """items : liste (id, instant, mots) triée par instant. Renvoie {id_rejeté: id_conservé}."""
    gardes, rejets = [], {}
    for id_, t, w in items:
        pris = None
        if len(w) >= C.JACCARD_MIN_MOTS:
            for g_id, g_t, g_w in reversed(gardes):
                if t - g_t > C.FENETRE_DOUBLON:
                    break
                if len(g_w) >= C.JACCARD_MIN_MOTS and jaccard(w, g_w) >= C.JACCARD_SEUIL:
                    pris = g_id
                    break
        if pris:
            rejets[id_] = pris
        else:
            gardes.append((id_, t, w))
    return rejets


def appliquer_regles(df):
    """Renvoie (df + colonnes regle / doublon_de, matrice « règle touchée » indépendante de l'ordre)."""
    rows = df.to_dict("records")
    regle = [None] * len(rows)
    touches = {rg["id"]: [False] * len(rows) for rg in REGLES_LIGNE}
    for i, r in enumerate(rows):
        for rg in REGLES_LIGNE:
            hit = bool(rg["test"](r))
            touches[rg["id"]][i] = hit
            if hit and regle[i] is None:
                regle[i] = rg["id"]
    out = df.copy()
    out["regle"] = regle
    out["doublon_de"] = None

    def restant():
        return out[out["regle"].isna()].assign(cle=lambda d: d["titre"].map(cle_titre)).sort_values(["publie_utc", "id"])

    # R09 : même source, même titre normalisé
    r = restant()
    idx = r.index[r.duplicated(["source", "cle"], keep="first").values]
    out.loc[idx, "regle"] = "R09_doublon_exact"
    out.loc[idx, "doublon_de"] = r.groupby(["source", "cle"])["id"].transform("first")[idx]

    # R10 : même titre dans >= AGENCE_MIN_SOURCES sources
    r = restant()
    nb_src = r.groupby("cle")["source"].transform("nunique")
    idx = r.index[((nb_src >= C.AGENCE_MIN_SOURCES) & r.duplicated("cle", keep="first")).values]
    out.loc[idx, "regle"] = "R10_agence_reprise"
    out.loc[idx, "doublon_de"] = r.groupby("cle")["id"].transform("first")[idx]

    # R11 : titres proches (Jaccard)
    r = restant()
    rej = doublons_approx([(x.id, x.publie_utc, mots(x.titre)) for x in r.itertuples()])
    masque = out["id"].isin(rej)
    out.loc[masque, "regle"] = "R11_doublon_approx"
    out.loc[masque, "doublon_de"] = out.loc[masque, "id"].map(rej)
    return out, pd.DataFrame(touches, index=df.index)
