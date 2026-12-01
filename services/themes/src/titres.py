"""Titre et description d'un thème, SANS modèle de langage.

Tout ce qui est écrit vient des titres d'articles du thème (groupes de mots réellement présents) ou de chiffres
calculés, assemblés par des gabarits fixes : même entrée, même sortie, et chaque mot peut être retrouvé dans un article.

Titre       groupes de mots (noms propres « Marion Wagon », expressions « petit bassin ») présents dans une grande part
            des articles du thème et rares ailleurs ; repli : titre d'article le plus central, nettoyé.
Description 1. le titre d'article central (médoïde)  2. ampleur : articles, sources, heures  3. mots-clés.
Cohérence   part des articles qui contiennent un groupe du titre ; en dessous du seuil le thème est marqué « mixte ».
"""
import re
import unicodedata
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from .naming import MOTS_VIDES

PARAMS = {
    "titre_max_car": 70,         # longueur maximale du titre
    "couverture_min": 0.4,       # un groupe de mots doit être dans au moins 40 % des articles du thème (et 2 articles)
    "couverture_titre_seul": 0.6,  # au-delà, un seul groupe suffit pour le titre ; sinon on en prend deux
    "fusion_perte_max": 0.10,    # « Marion » et « Marion Wagon » : on garde le plus long s'il perd moins de 10 points
    "fusion_perte_nom_max": 0.35,  # idem pour un nom propre (« Antoine Dupont » remplace « Dupont », « Guerre en Ukraine »
                                   # remplace « Ukraine »), si le groupe plus long couvre au moins 50 % des articles
    "coherence_min": 0.5,        # en dessous, le thème est marqué « mixte »
    "description_max_car": 160,
    "sources_max": 4,            # sources citées dans la description
    "mots_cles_description": 5,
    "fuseau": "Europe/Paris",
}

# --- nettoyage --------------------------------------------------------------------------------------------------------

_SEP = r"(?:[.:,;|–—-]\s*|\s-\s+)"
PREFIXE = re.compile(
    r"^\s*(?:en\s+direct|direct|live|reportage|portrait|[ée]dito|[ée]ditorial|analyse|enqu[êe]te|interview|tribune"
    r"|chronique|vid[ée]o|podcast|r[ée]cit|d[ée]cryptage|[ée]clairage|vrai\s+ou\s+faux|infographies?|diaporama"
    r"|exclusif|chronologie|en\s+images?)\s*" + _SEP, re.I)
SUFFIXE = re.compile(r"\s*(?:\.{2,}|…|[-–])?\s*suivez\b.*$", re.I)
ANNEXE = re.compile(r"\s*[(\[](?:vid[ée]o|photos?|podcast|en\s+images?)[)\]]\s*$", re.I)
GUILLEMETS = re.compile("[«»“”\"]")


def nettoyer_titre(titre):
    """Titre d'article sans préfixe de format (DIRECT., REPORTAGE.…), guillemets ni « Suivez les dernières infos »."""
    t = unicodedata.normalize("NFC", titre if isinstance(titre, str) else "").replace("’", "'").replace("‘", "'")
    for _ in range(3):  # « EN DIRECT - Reportage : … » : plusieurs préfixes possibles
        sans = PREFIXE.sub("", t, count=1)
        if sans == t:
            break
        t = sans
    t = ANNEXE.sub("", SUFFIXE.sub("", t))
    t = re.sub(r"\s+,", ",", re.sub(r"\s+", " ", GUILLEMETS.sub("", t))).strip(" .:;,-–—…")
    return t[:1].upper() + t[1:]


def tronquer(texte, maximum):
    """Coupe à la limite d'un mot, avec « … ». Ne touche pas un texte déjà assez court."""
    if len(texte) <= maximum:
        return texte
    coupe = texte[:maximum - 1].rsplit(" ", 1)[0].rstrip(" ,;:-–")
    return (coupe or texte[:maximum - 1]) + "…"


def sans_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norme(s):
    return sans_accents(s).casefold()


# --- extraction des groupes de mots -----------------------------------------------------------------------------------

MOT = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
LIAISONS = {"de", "du", "des", "d", "la", "le", "les", "von", "van"}  # « Afrique du Sud », « Marine Le Pen »
STOP = {norme(m) for m in MOTS_VIDES} | {"l", "d", "s", "n", "c", "j", "m", "t", "qu", "direct", "live", "infos", "info",
                                         "photos", "suivez", "dernieres", "reportage", "portrait", "a"}
MAX_NGRAMME, MAX_NOMME = 4, 5


def analyser(titre):
    """Groupes de mots d'un titre déjà nettoyé : {clé (mots sans accents ni casse): (forme écrite, est un nom propre)}.

    Nom propre : suite d'au moins 2 mots à majuscule, ou mot à majuscule qui n'ouvre pas le titre (« Ukraine »)."""
    mots = [(m.group(), m.start(), m.end()) for m in MOT.finditer(titre)]
    n = [norme(w) for w, _, _ in mots]
    # un groupe ne franchit jamais une ponctuation (« écoles… A quoi », « Attal, Lisnard ») ; une majuscule qui suit
    # « : », « . », « ? »… ouvre une phrase : ce n'est pas un indice de nom propre
    ecart = [titre[mots[k][2]:mots[k + 1][1]] for k in range(len(mots) - 1)]
    colle = [not re.search(r"[^\s'-]", e) for e in ecart]  # espace, apostrophe ou tiret seulement
    debut = [True] + [bool(re.search(r"[:.?!…;|–—]", e)) for e in ecart]
    est_nomme = [w[:1].isupper() and n[i] not in STOP and not n[i].isdigit() for i, (w, _, _) in enumerate(mots)]
    out = {}

    def ajouter(a, b, nomme=False):  # mots a..b inclus
        cle = tuple(n[a:b + 1])
        deja = out.get(cle)
        out[cle] = (deja[0] if deja else titre[mots[a][1]:mots[b][2]], nomme or bool(deja and deja[1]))

    # 1. noms propres : suites de mots à majuscule (liaisons permises entre deux majuscules) et leurs sous-suites
    i = 0
    while i < len(mots):
        if not est_nomme[i]:
            i += 1
            continue
        j = i
        while True:
            if j + 1 < len(mots) and est_nomme[j + 1] and colle[j]:
                j += 1
            elif j + 2 < len(mots) and n[j + 1] in LIAISONS and est_nomme[j + 2] and colle[j] and colle[j + 1]:
                j += 2
            else:
                break
        for a in range(i, j + 1):
            for b in range(a, min(j, a + MAX_NOMME - 1) + 1):
                if est_nomme[a] and est_nomme[b] and (a < b or len(n[a]) >= 3):
                    ajouter(a, b, nomme=a < b or not debut[a])
        i = j + 1
    # 2. mots simples (4 lettres ou plus) et expressions de 2 à 4 mots, sans mot vide aux extrémités
    for a in range(len(mots)):
        if n[a] not in STOP and not n[a].isdigit() and len(n[a]) >= 4:
            ajouter(a, a)
        for b in range(a + 1, min(len(mots), a + MAX_NGRAMME)):
            if not colle[b - 1]:
                break
            if n[a] in STOP or n[b] in STOP or all(x.isdigit() for x in n[a:b + 1]):
                continue
            ajouter(a, b)
    return out


def est_sous_suite(petit, grand):
    return len(petit) < len(grand) and any(grand[k:k + len(petit)] == petit for k in range(len(grand) - len(petit) + 1))


def forme(compteur):
    """Forme écrite retenue : la plus fréquente, à égalité celle qui a le plus de majuscules."""
    return max(compteur.items(), key=lambda kv: (kv[1], sum(c.isupper() for c in kv[0]), kv[0]))[0]


def choisir_groupes(titres, df_global, p, combien=5):
    """Groupes de mots du thème, du meilleur au moins bon : [{cle, forme, couverture, docs}] (tous non emboîtés)."""
    docs = [analyser(t) for t in titres]
    n = len(docs)
    df = Counter(cle for d in docs for cle in d)
    formes, nommes = defaultdict(Counter), set()
    for d in docs:
        for cle, (f, nomme) in d.items():
            formes[cle][f] += 1
            if nomme:
                nommes.add(cle)
    cands = {}
    for cle, c in df.items():
        if c >= 2 and c / n >= p["couverture_min"]:
            precision = c / max(df_global.get(cle, c), c)  # part des articles porteurs de ce groupe qui sont dans ce thème
            cands[cle] = {"cle": cle, "forme": forme(formes[cle]), "couverture": c / n, "docs": c,
                          "nomme": cle in nommes, "score": c / n * precision ** 0.5}
    choisis = []
    while cands:
        meilleur = max(cands.values(), key=lambda x: (round(x["score"], 9), x["nomme"], len(x["cle"]), len("".join(x["cle"])), x["cle"]))
        # un groupe plus long qui contient le meilleur et ne perd presque aucun article le remplace
        while True:
            longs = [x for x in cands.values() if est_sous_suite(meilleur["cle"], x["cle"])
                     and x["couverture"] >= meilleur["couverture"] - (
                         p["fusion_perte_nom_max"] if meilleur["nomme"] and x["couverture"] >= 0.5
                         and (x["nomme"] or x["cle"][-len(meilleur["cle"]):] == meilleur["cle"])
                         else p["fusion_perte_max"])
                     # « Pedro Sanchez » ne devient pas « Pedro Sanchez démissionne », mais « Ukraine » peut devenir
                     # « Guerre en Ukraine » : un nom propre se laisse précéder de mots, pas suivre
                     and (x["nomme"] or not meilleur["nomme"] or x["cle"][-len(meilleur["cle"]):] == meilleur["cle"])]
            if not longs:
                break
            meilleur = max(longs, key=lambda x: (x["couverture"], len(x["cle"]), x["cle"]))
        choisis.append(meilleur)
        mots = set(meilleur["cle"])
        racines = {m[:5] for m in mots if len(m) >= 5}  # « nucléaire » et « nucléaires » sont un seul sujet
        cands = {k: v for k, v in cands.items()
                 if not mots & set(k) and not racines & {m[:5] for m in k if len(m) >= 5}}  # rien en commun avec ce choix
        if len(choisis) >= combien:
            break
    return choisis, docs


def majuscule(t):
    return t[:1].upper() + t[1:]


def medoide(vecteurs):
    """Indice de l'article le plus proche du centre du thème (vecteurs de norme 1 : produit scalaire = cosinus)."""
    v = np.asarray(vecteurs, dtype=np.float64)
    centre = v.mean(axis=0)
    norme_c = np.linalg.norm(centre)
    return int(np.argmax(v @ (centre / norme_c))) if norme_c else 0


# --- fiche d'un thème --------------------------------------------------------------------------------------------------

def titre_et_coherence(titres, df_global, vecteurs, p):
    """Renvoie {titre, titre_methode, coherence, mixte, groupes, medoide} pour un thème."""
    groupes, docs = choisir_groupes(titres, df_global, p)
    centre = medoide(vecteurs)
    if groupes:
        # un groupe suffit s'il couvre assez d'articles ET nomme précisément (≥ 2 mots : « Marion Wagon ») ; un mot seul
        # (« accord », « Iran ») est complété par un second groupe
        seul = groupes[0]["nomme"] and len(groupes[0]["cle"]) >= 2 and groupes[0]["couverture"] >= p["couverture_titre_seul"]
        k = 1 if seul or len(groupes) == 1 else 2
        retenus = groupes[:k]
        titre = " · ".join(g["forme"] for g in retenus)
        methode = "groupe"
        cles = [g["cle"] for g in retenus]
        coherence = sum(any(c in d for c in cles) for d in docs) / len(docs)
    else:
        titre, methode, coherence = titres[centre], "repli", 0.0
    return {"titre": tronquer(majuscule(titre), p["titre_max_car"]), "titre_methode": methode,
            "coherence": round(coherence, 3), "mixte": coherence < p["coherence_min"], "groupes": groupes,
            "medoide": titres[centre]}


def horaires(publie, connue, fuseau):
    """« le 30/11 entre 07 h 12 et 21 h 40 » ; ne retient que les articles dont l'heure est réellement connue."""
    ts = [pd.Timestamp(t).tz_convert(fuseau) for t, ok in zip(publie, connue) if ok and not pd.isna(t)]
    if not ts:
        return ""
    a, b = min(ts), max(ts)
    h = lambda t: f"{t.hour:02d} h {t.minute:02d}"  # noqa: E731
    if a.date() == b.date():
        return f"le {a:%d/%m} " + (f"vers {h(a)}" if h(a) == h(b) else f"entre {h(a)} et {h(b)}")
    return f"entre le {a:%d/%m} à {h(a)} et le {b:%d/%m} à {h(b)}"


def phrase(texte):
    return texte if texte.endswith((".", "!", "?", "…")) else texte + "."


def description(fiche, articles, mots_cles, noms_sources, p):
    """Trois phrases à gabarit fixe. `articles` : DataFrame du thème (source, publie_le, heure_connue)."""
    centre = tronquer(nettoyer_titre(fiche["medoide"]), p["description_max_car"])
    fait = f"Sujets variés, par exemple : « {centre} »." if fiche["mixte"] else phrase(centre)
    par_source = Counter(articles["source"]).most_common()
    par_source.sort(key=lambda kv: (-kv[1], noms_sources.get(kv[0], kv[0])))
    noms = [noms_sources.get(s, s) for s, _ in par_source]
    cites = ", ".join(noms[:p["sources_max"]]) + (", …" if len(noms) > p["sources_max"] else "")
    n = len(articles)
    quand = horaires(articles["publie_le"], articles["heure_connue"], p["fuseau"])
    ampleur = (f"{n} article{'s' if n > 1 else ''} dans {len(noms)} source{'s' if len(noms) > 1 else ''} ({cites})"
               + (f", publiés {quand}" if quand else "") + ".")
    mots = f"Mots-clés : {', '.join(mots_cles[:p['mots_cles_description']])}." if mots_cles else ""
    return " ".join(x for x in (fait, ampleur, mots) if x)


def departager(fiches):
    """Deux thèmes d'un même run n'ont jamais le même titre : le plus petit reçoit son groupe de mots suivant."""
    vus = defaultdict(list)
    for theme, f in fiches.items():
        vus[f["titre"].casefold()].append(theme)
    for themes in vus.values():
        for theme in sorted(themes, key=lambda t: -fiches[t]["taille"])[1:]:
            f = fiches[theme]
            deja = f["titre"].casefold()
            autre = next((g["forme"] for g in f["groupes"] if g["forme"].casefold() not in deja), None)
            f["titre"] = tronquer(f"{f['titre']} · {autre}" if autre else f"{f['titre']} ({theme})", 90)


def habiller(df, labels, vecteurs, mots_cles, noms_sources=None, params=None):
    """{thème: {titre, description, titre_methode, coherence, mixte, sources}} pour tous les thèmes (hors bruit).

    df      articles du run (titre, source, publie_le, heure_connue), alignés sur labels et vecteurs
    labels  numéro de thème par article, -1 = bruit ;  mots_cles  {thème: {"mots_cles": [...]}} tel que renvoyé par naming.nommer
    """
    p = {**PARAMS, **(params or {})}
    noms_sources = noms_sources or {}
    labels = np.asarray(labels)
    vecteurs = np.asarray(vecteurs)
    propres = [nettoyer_titre(t) for t in df["titre"]]
    df_global = Counter(cle for t in propres for cle in analyser(t))
    fiches = {}
    for c in sorted({int(x) for x in labels if x >= 0}):
        idx = np.flatnonzero(labels == c)
        titres = [propres[i] for i in idx]
        fiche = titre_et_coherence(titres, df_global, vecteurs[idx], p)
        fiche["taille"] = len(idx)
        fiche["articles"] = df.iloc[idx]
        fiches[c] = fiche
    departager(fiches)
    sortie = {}
    for c, f in fiches.items():
        sortie[c] = {"titre": f["titre"], "titre_methode": f["titre_methode"], "coherence": f["coherence"],
                     "mixte": bool(f["mixte"]),
                     "description": description(f, f["articles"], mots_cles.get(c, {}).get("mots_cles", []), noms_sources, p),
                     "sources": [noms_sources.get(s, s) for s, _ in Counter(f["articles"]["source"]).most_common()]}
    return sortie
