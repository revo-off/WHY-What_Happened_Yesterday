"""Contrôles, alerte mail et exécution complète sur des dossiers temporaires (aucun réseau, aucune base)."""
import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from src import alert, checks, job, pipeline, report
from src import config as C

PUBLIE = "2026-11-30T09:00:00+00:00"
RECUPERE = "2026-11-30T10:00:00+00:00"


def item(source, n, titre=None, publie=PUBLIE, **extra):
    return {"id": f"{source}{n}", "source": source, "lien": f"https://{source}.fr/article-{n}",
            # mots tous distincts d'un item à l'autre : sinon R11 (titres proches) les prendrait pour des doublons
            "titre": titre or f"Sujet {source}{n} " + " ".join(f"{source}{n}mot{k}" for k in range(6)),
            "resume": "Un extrait.", "publie_le": publie, "recupere_le": RECUPERE, "rubrique": None, **extra}


@pytest.fixture
def monde(tmp_path, monkeypatch):
    """Un bronze, un journal de collecte frais, une config de sources : tout dans tmp_path."""
    bronze = tmp_path / "data" / "bronze"
    cfg = {"BRONZE_DIR": bronze, "SILVER_DIR": tmp_path / "data" / "silver", "RAPPORTS_DIR": tmp_path / "rapports",
           "COLLECTE_LOG": tmp_path / "logs" / "collecte.jsonl", "LOG_FILE": tmp_path / "logs" / "qualite.jsonl",
           "ALERT_STATE": tmp_path / "logs" / "alerte.json", "FEEDS_FILE": tmp_path / "sources.yml"}
    for k, v in cfg.items():
        monkeypatch.setattr(C, k, str(v))
    monkeypatch.setattr(C, "RESEND_API_KEY", "")
    monkeypatch.setattr(C, "ALERT_MAIL_TO", "equipe@exemple.fr")

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "collecte.jsonl").write_text(
        json.dumps({"evt": "run", "ts": datetime.now(timezone.utc).isoformat(), "sources": 2, "echecs": 0}) + "\n", encoding="utf-8")
    (tmp_path / "sources.yml").write_text(
        "feeds:\n  - {id: a, name: A, url: 'https://a/rss'}\n  - {id: b, name: B, url: 'https://b/rss'}\n", encoding="utf-8")

    def ecrire(items):
        for it in items:
            d = bronze / it["source"]
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{it['id']}.json").write_text(json.dumps(it, ensure_ascii=False), encoding="utf-8")

    ecrire([item("a", 1), item("a", 2), item("b", 1), item("b", 2, publie="2026-12-05T09:00:00+00:00")])  # b2 : date future
    return tmp_path, ecrire


# --- exécution complète ------------------------------------------------------------------------


def test_executer_de_bout_en_bout(monde):
    tmp, _ = monde

    res = job.executer()

    assert res["ok"] is True and res["alerte"] == "aucun_probleme"
    assert (res["entres"], res["gardes"], res["rejetes"]) == (4, 3, 1)
    assert res["rejets_par_regle"] == {"R06_date_future": 1}
    propres = pd.read_parquet(tmp / "data" / "silver" / "articles_propres.parquet")
    rejets = pd.read_parquet(tmp / "data" / "silver" / "rejets.parquet")
    assert len(propres) == 3 and rejets["regle"].tolist() == ["R06_date_future"]
    # le rapport porte la date du jour d'exécution, pas celle des données : on ne fige pas de date dans le test
    assert res["rapport"] == f"qualite-{datetime.now(timezone.utc):%Y-%m-%d}.md"
    assert (tmp / "rapports" / res["rapport"]).read_text(encoding="utf-8").startswith("# Rapport de qualité")


def test_flux_sans_date_lue_dans_le_lien_heure_inconnue(monde):
    """Le Parisien : pas de date dans le flux, mais le lien finit par -JJ-MM-AAAA-ID.php. Jour seul : l'heure n'est pas connue."""
    tmp, ecrire = monde
    ecrire([item("p", 1, publie=None, lien="https://p.fr/sujet-30-11-2026-ABCDEF123.php")])

    res = job.executer()

    assert res["gardes"] == 4 and res["rejets_par_regle"] == {"R06_date_future": 1}
    propres = pd.read_parquet(tmp / "data" / "silver" / "articles_propres.parquet").set_index("id")
    assert not propres.loc["p1", "heure_connue"] and propres.loc["p1", "publie_le"] == pd.Timestamp("2026-11-30T00:00:00Z")
    assert propres.loc[["a1", "a2", "b1"], "heure_connue"].all()


def test_sorties_ne_contiennent_aucune_donnee_personnelle(monde):
    tmp, ecrire = monde
    ecrire([item("a", 9, payload={"author": "Jeanne Dupont"})])

    job.executer()

    propres = pd.read_parquet(tmp / "data" / "silver" / "articles_propres.parquet")
    assert list(propres.columns) == ["id", "source", "lien", "titre", "extrait", "publie_le", "heure_connue", "brut_path"]
    assert "Jeanne Dupont" not in propres.to_json()


def test_tracabilite_d_un_article_propre_vers_son_brut(monde):
    tmp, _ = monde
    _, df, _, _ = pipeline.traiter()

    trace = pipeline.tracer(df, "a1", base=tmp / "data")

    assert trace["brut_path"] == "bronze/a/a1.json"
    assert trace["brut"]["lien"] == "https://a.fr/article-1"


def test_bronze_vide_n_est_pas_ok(monde):
    tmp, _ = monde
    for p in (tmp / "data" / "bronze").rglob("*.json"):
        p.unlink()
    assert job.executer()["ok"] is False


# --- contrôles ---------------------------------------------------------------------------------


def _etat():
    _, df, touches, _ = pipeline.traiter()
    return df, report.statistiques(df, touches)


def test_source_muette_est_detectee(monde):
    df, st = _etat()
    res = checks.controles(df, st, {"ts": datetime.now(timezone.utc).isoformat(), "echecs": 0},
                           configurees={"a", "b", "c"})
    muette = next(c for c in res if c["contrôle"].startswith("Aucune source muette"))
    assert not muette["ok"] and muette["détail"] == "c"


def test_taux_de_rejet_trop_haut_est_detecte(monde):
    _, ecrire = monde
    ecrire([item("z", n, publie="2026-12-05T09:00:00+00:00") for n in range(5)])   # 100 % de dates futures
    df, st = _etat()
    res = checks.controles(df, st, {"ts": datetime.now(timezone.utc).isoformat(), "echecs": 0}, configurees={"a", "b"})
    taux = next(c for c in res if c["contrôle"].startswith("Taux de rejet"))
    assert not taux["ok"] and taux["détail"] == "z"


def _jour(source, jour, total, rejetes):
    """`total` items collectés le `jour` de novembre 2026, dont `rejetes` rejetés (date future)."""
    return [item(source, f"j{jour}n{n}", publie=f"2026-{'12' if n < rejetes else '11'}-{jour}T09:00:00+00:00",
                 recupere_le=f"2026-11-{jour}T10:00:00+00:00") for n in range(total)]


def _hausse():
    df, _ = _etat()
    return checks.controle_hausse(df)


@pytest.mark.parametrize("veille, jour, ok", [
    (1, 6, False),   # 10 % -> 60 %
    (5, 8, False),   # +30 points pile
    (1, 3, True),    # +20 points
    (8, 1, True),    # baisse
])
def test_hausse_brutale_du_taux_de_rejet(monde, veille, jour, ok):
    _, ecrire = monde
    ecrire(_jour("z", 29, 10, veille) + _jour("z", 30, 10, jour))

    res = _hausse()

    assert res["ok"] is ok
    assert ok or res["détail"] == f"z : {veille * 10}% → {jour * 10}% (collecte du 2026-11-30)"


@pytest.mark.parametrize("items", [
    _jour("z", 29, 9, 0) + _jour("z", 30, 10, 10),     # trop peu d'items la veille
    _jour("z", 29, 10, 0) + _jour("z", 30, 9, 9),      # trop peu d'items le jour même
    _jour("z", 28, 10, 0) + _jour("z", 30, 10, 10),    # pas de collecte la veille
], ids=["veille_trop_petite", "jour_trop_petit", "veille_absente"])
def test_hausse_non_comparable_n_alerte_pas(monde, items):
    _, ecrire = monde
    ecrire(items)
    res = _hausse()
    assert res["ok"] and res["valeur"] == "non comparable"


def test_hausse_brutale_envoie_un_mail_et_une_autre_source_en_renvoie_un(monde, mails):
    _, ecrire = monde
    t0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    ecrire(_jour("y", 29, 10, 0) + _jour("y", 30, 10, 5))
    df, st = _etat()
    assert alert.alerter([checks.controle_hausse(df)], st, "j", maintenant=t0) == "envoye"
    assert alert.alerter([checks.controle_hausse(df)], st, "j", maintenant=t0) == "deja_signale"

    ecrire(_jour("z", 29, 10, 0) + _jour("z", 30, 10, 5))
    df, st = _etat()
    assert alert.alerter([checks.controle_hausse(df)], st, "j", maintenant=t0) == "envoye"
    assert "z : 0% → 50%" in mails[-1][1]


def test_collecte_perimee_ou_absente(monde):
    df, st = _etat()
    vieux = checks.controles(df, st, {"ts": "2026-11-30T05:00:00+00:00", "echecs": 0}, configurees={"a", "b"},
                             maintenant=datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc))
    assert not next(c for c in vieux if c["contrôle"].startswith("Fraîcheur"))["ok"]
    absent = checks.controles(df, st, None, configurees={"a", "b"})
    assert not next(c for c in absent if c["contrôle"] == "La collecte a tourné")["ok"]


# --- alerte mail -------------------------------------------------------------------------------


@pytest.fixture
def mails(monkeypatch):
    envoyes = []
    monkeypatch.setattr(alert, "envoyer", lambda sujet, corps: envoyes.append((sujet, corps)))
    monkeypatch.setattr(C, "RESEND_API_KEY", "re_test")
    return envoyes


def _ko(*noms):
    return [{"contrôle": n, "valeur": 1, "seuil": 0, "ok": False, "détail": "d"} for n in noms]


def test_pas_de_mail_sans_cle(monde):
    df, st = _etat()
    assert alert.alerter(_ko("Aucune date future"), st, "2026-11-30") == "non_configure"


def test_mail_envoye_puis_pas_de_renvoi_du_meme_probleme(monde, mails):
    df, st = _etat()
    maintenant = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)

    assert alert.alerter(_ko("Aucune date future"), st, "2026-11-30", maintenant=maintenant) == "envoye"
    assert alert.alerter(_ko("Aucune date future"), st, "2026-11-30", maintenant=maintenant) == "deja_signale"

    assert len(mails) == 1
    sujet, corps = mails[0]
    assert "1 contrôle(s) en échec" in sujet and "Aucune date future" in corps


def test_mail_renvoye_si_le_probleme_change_ou_apres_24h_ou_apres_retour_a_la_normale(monde, mails):
    df, st = _etat()
    t0 = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alert.alerter(_ko("A"), st, "j", maintenant=t0)

    assert alert.alerter(_ko("A", "B"), st, "j", maintenant=t0) == "envoye"                    # l'ensemble a changé
    assert alert.alerter(_ko("A", "B"), st, "j", maintenant=t0.replace(day=1, month=12)) == "envoye"   # > 24 h
    assert alert.alerter([], st, "j", maintenant=t0) == "aucun_probleme"                       # tout va bien
    assert alert.alerter(_ko("A", "B"), st, "j", maintenant=t0) == "envoye"                    # récidive
    assert len(mails) == 4


def test_echec_d_envoi_ne_plante_pas_et_ne_memorise_pas(monde, monkeypatch):
    df, st = _etat()
    monkeypatch.setattr(C, "RESEND_API_KEY", "re_test")

    def casse(*a):
        raise RuntimeError("HTTP 500")

    monkeypatch.setattr(alert, "envoyer", casse)
    assert alert.alerter(_ko("A"), st, "j").startswith("echec_envoi")
    monkeypatch.setattr(alert, "envoyer", lambda *a: None)
    assert alert.alerter(_ko("A"), st, "j") == "envoye"      # pas « déjà signalé » : le premier mail n'était pas parti


def test_envoyer_appelle_l_api_resend(monkeypatch):
    appels = []

    class Reponse:
        ok, status_code, text = True, 200, ""

    monkeypatch.setattr(alert.requests, "post", lambda url, **kw: appels.append((url, kw)) or Reponse())
    monkeypatch.setattr(C, "RESEND_API_KEY", "re_test")
    monkeypatch.setattr(C, "ALERT_MAIL_FROM", "WHY <alerte@exemple.fr>")
    monkeypatch.setattr(C, "ALERT_MAIL_TO", "a@exemple.fr, b@exemple.fr")

    alert.envoyer("sujet", "corps")

    url, kw = appels[0]
    assert url == "https://api.resend.com/emails"
    assert kw["headers"] == {"Authorization": "Bearer re_test"}
    assert kw["json"] == {"from": "WHY <alerte@exemple.fr>", "to": ["a@exemple.fr", "b@exemple.fr"],
                          "subject": "sujet", "text": "corps"}

    Reponse.ok, Reponse.status_code, Reponse.text = False, 403, "domain is not verified"
    with pytest.raises(RuntimeError, match="403.*not verified"):
        alert.envoyer("sujet", "corps")
