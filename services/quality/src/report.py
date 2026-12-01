"""Rapport de qualité d'un passage : entrés / gardés / rejetés, par règle, par source, top 5, règles gourmandes."""
import pandas as pd

from . import config as C
from .rules import IDS


def statistiques(df, touches):
    """Tous les chiffres du rapport, sous forme de DataFrames/Series réutilisables (notebook, markdown, métriques)."""
    propres = df[df["regle"].isna()]
    rejets = df[df["regle"].notna()]
    entrees = len(df)

    par_source = df.assign(garde=df["regle"].isna()).groupby("source").agg(entrees=("id", "size"), gardes=("garde", "sum"))
    par_source["rejetes"] = par_source["entrees"] - par_source["gardes"]
    par_source["taux_rejet"] = par_source["rejetes"] / par_source["entrees"]

    par_regle = df["regle"].value_counts().reindex(IDS, fill_value=0)
    croisement = pd.crosstab(rejets["source"], rejets["regle"]).reindex(index=par_source.index, columns=IDS, fill_value=0)
    part_source = croisement.div(par_source["entrees"], axis=0)

    top_regles = par_regle.sort_values(ascending=False).head(5)
    top_source_regle = (rejets.groupby(["source", "regle"]).size().sort_values(ascending=False).head(5)
                        if len(rejets) else pd.Series(dtype=int))

    # touchée = la règle aurait écarté l'item même si une autre passait avant ; retenue = elle l'a réellement écarté
    suivi = pd.DataFrame({"touchees": touches.sum(), "retenues": par_regle.reindex(touches.columns)})
    suivi["masquees_par_une_autre"] = suivi["touchees"] - suivi["retenues"]

    gourmandes = [(s, r, p) for (s, r), p in part_source.stack().items() if p > C.GOURMAND_PART_SOURCE]
    if entrees:
        gourmandes += [("(toutes sources)", r, n / entrees) for r, n in par_regle.items() if n / entrees > C.GOURMAND_PART_GLOBAL]
    gourmandes = pd.DataFrame(gourmandes, columns=["source", "règle", "part"])

    return {"entrees": entrees, "gardes": len(propres), "rejetes": len(rejets), "par_source": par_source,
            "par_regle": par_regle, "croisement": croisement, "part_source": part_source, "top_regles": top_regles,
            "top_source_regle": top_source_regle, "suivi": suivi, "gourmandes": gourmandes}


def md_table(d):
    d = d.reset_index()
    lignes = ["| " + " | ".join(map(str, d.columns)) + " |", "|" + "---|" * len(d.columns)]
    lignes += ["| " + " | ".join(str(v) for v in r) + " |" for r in d.itertuples(index=False)]
    return "\n".join(lignes)


def markdown(st, controles, titre, repares=0):
    """Rapport archivé (data/rapports/qualite-AAAA-MM-JJ.md)."""
    e, g, r = st["entrees"], st["gardes"], st["rejetes"]
    part = (lambda n: f"{n / e:.1%}") if e else (lambda n: "n/a")
    top = st["top_regles"][st["top_regles"] > 0].rename("rejetés").rename_axis("règle").to_frame()
    par_source = st["par_source"].sort_values("taux_rejet", ascending=False).assign(
        taux_rejet=lambda d: d["taux_rejet"].map("{:.1%}".format))
    gourmandes = st["gourmandes"]
    ctrl = pd.DataFrame(controles).assign(ok=lambda d: d["ok"].map({True: "OK", False: "ÉCHEC"})).set_index("contrôle")
    return "\n\n".join([
        f"# {titre}",
        f"**Entrés** : {e} · **Gardés** : {g} ({part(g)}) · **Rejetés** : {r} ({part(r)}) · encodages réparés : {repares}",
        "## Rejets par règle\n\n" + md_table(st["par_regle"].rename("rejetés").rename_axis("règle").to_frame()),
        "## Top 5 des règles\n\n" + (md_table(top) if len(top) else "Aucun rejet."),
        "## Par source\n\n" + md_table(par_source),
        "## Règles possiblement trop gourmandes\n\n" + (
            md_table(gourmandes.assign(part=lambda d: d["part"].map("{:.0%}".format)).set_index("source"))
            if len(gourmandes) else "Aucune."),
        "## Contrôles de données\n\n" + md_table(ctrl),
    ])
