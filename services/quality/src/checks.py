"""Contrôles de données : des faits vérifiés sur les vraies données (pas du test de code).

Assertions maison plutôt qu'un outil dédié (Great Expectations, Soda...) : 10 faits simples, aucune dépendance
de plus, et chaque contrôle renvoie une valeur chiffrée qu'on publie telle quelle en métrique et dans le mail.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import config as C


def sources_configurees(path=None):
    """Identifiants des sources de config/sources.yml qui ont une URL. Vide si le fichier est illisible."""
    try:
        import yaml

        feeds = yaml.safe_load(Path(path or C.FEEDS_FILE).read_text(encoding="utf-8"))["feeds"]
        return {f["id"] for f in feeds if f.get("url")}
    except Exception:  # noqa: BLE001 - un fichier de config absent ne doit pas faire planter le contrôle
        return set()


def controle(nom, valeur, seuil, ok, detail=""):
    return {"contrôle": nom, "valeur": valeur, "seuil": seuil, "ok": bool(ok), "détail": detail}


def hausses_rejet(df):
    """Évolution du taux de rejet par source entre le dernier jour de collecte et la veille.

    Le jour est celui de la collecte (un item sans date de publication compte aussi). Les sources qui n'ont pas
    TAUX_HAUSSE_MIN_ITEMS items chacun des deux jours sont ignorées : sur 3 articles, un rejet ne dit rien.
    Renvoie (dernier jour ou None, DataFrame indexé par source : veille, jour, hausse)."""
    d = df.assign(date=df["recupere_utc"].dt.tz_convert(C.FUSEAU).dt.date, rejete=df["regle"].notna())
    d = d[d["recupere_utc"].notna()]
    vide = pd.DataFrame(columns=["veille", "jour", "hausse"], dtype=float)
    if d.empty:
        return None, vide
    jour = d["date"].max()

    def taux(date):
        g = d[d["date"] == date].groupby("source")["rejete"].agg(["size", "mean"])
        return g.loc[g["size"] >= C.TAUX_HAUSSE_MIN_ITEMS, "mean"]

    t = pd.concat({"veille": taux(jour - timedelta(days=1)), "jour": taux(jour)}, axis=1, join="inner")
    return jour, t.assign(hausse=t["jour"] - t["veille"]) if len(t) else vide


def controle_hausse(df):
    """Règle intermédiaire, sous le seuil absolu TAUX_REJET_MAX : le taux d'une source bondit d'un jour à l'autre."""
    jour, t = hausses_rejet(df)
    # arrondi : 0.4 - 0.1 vaut 0.30000000000000004, et 0.8 - 0.5 un peu moins que 0.3
    brusques = t[t["hausse"].round(6) >= C.TAUX_HAUSSE_MAX].sort_index()
    detail = ", ".join(f"{s} : {r.veille:.0%} → {r.jour:.0%}" for s, r in brusques.iterrows())
    res = controle("Pas de hausse brutale du taux de rejet d'un jour à l'autre",
                   f"{t['hausse'].max() * 100:+.0f} pts" if len(t) else "non comparable",
                   f"< +{C.TAUX_HAUSSE_MAX * 100:.0f} pts", brusques.empty,
                   f"{detail} (collecte du {jour})" if detail else "")
    if detail:
        # clé d'alerte : une autre source ou un autre jour = nouveau problème, donc nouveau mail
        res["cle"] = f"{res['contrôle']}:{jour}:{','.join(brusques.index)}"
    return res


def controles(df, stats, dernier, configurees=None, maintenant=None):
    """Liste de contrôles. `dernier` = dernier événement `run` du collecteur (dict) ou None."""
    maintenant = maintenant or datetime.now(timezone.utc)
    propres = df[df["regle"].isna()]
    par_source = stats["par_source"]

    n_futur = int((propres["publie_utc"] > propres["recupere_utc"] + C.TOLERANCE_FUTUR).sum())
    n_vides = int((propres["titre"].fillna("").str.len() < C.TITRE_MIN).sum())
    n_dup = int(propres.duplicated(["source", "lien"]).sum())
    n_liens = int((~propres["lien"].fillna("").str.match(r"https?://")).sum())
    n_long = int((propres["resume"].fillna("").str.len() > C.EXTRAIT_MAX).sum())
    trop_rejetees = par_source.index[par_source["taux_rejet"] > C.TAUX_REJET_MAX].tolist()
    configurees = configurees if configurees is not None else (sources_configurees() or set(df["source"]))
    muettes = sorted(configurees - set(propres["source"]))
    taux_max = par_source["taux_rejet"].max() if len(par_source) else 0.0

    res = [
        controle("Aucune date future", n_futur, 0, n_futur == 0),
        controle("Aucun titre vide", n_vides, 0, n_vides == 0),
        controle("Aucun doublon (source, lien)", n_dup, 0, n_dup == 0),
        controle("Tous les liens sont http(s)", n_liens, 0, n_liens == 0),
        controle(f"Extraits <= {C.EXTRAIT_MAX} caractères", n_long, 0, n_long == 0),
        controle("Taux de rejet max par source", f"{taux_max:.0%}", f"<= {C.TAUX_REJET_MAX:.0%}",
                 not trop_rejetees, ", ".join(trop_rejetees)),
        controle_hausse(df),
        controle("Aucune source muette (0 item gardé)", len(muettes), 0, not muettes, ", ".join(muettes)),
    ]
    if dernier is None:
        res.append(controle("La collecte a tourné", "aucun passage", ">= 1", False, "journal de collecte vide ou absent"))
    else:
        ts = pd.Timestamp(dernier["ts"])
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
        age = maintenant - ts.to_pydatetime()
        echecs = int(dernier.get("echecs", 0))
        res.append(controle("Aucune source en échec au dernier passage", echecs, 0, echecs == 0))
        res.append(controle("Fraîcheur : âge du dernier passage", f"{age.total_seconds() / 3600:.1f} h",
                            f"<= {C.FRAICHEUR_MAX.total_seconds() / 3600:.0f} h", age <= C.FRAICHEUR_MAX,
                            f"dernier passage : {dernier['ts']}"))
    return res
