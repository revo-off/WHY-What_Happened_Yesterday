from datetime import datetime, timedelta, timezone

import pandas as pd

from src import normalize as N
from src import rules


def test_corriger_encodage_repare_le_mojibake():
    assert N.corriger_encodage("Ã©conomie rÃ©siste") == "économie résiste"


def test_corriger_encodage_laisse_le_texte_sain_et_les_non_textes():
    assert N.corriger_encodage("déjà correct") == "déjà correct"
    assert N.corriger_encodage(None) is None


def test_retirer_html_balises_et_entites():
    assert N.retirer_html("<p>Un &amp; deux&nbsp;!</p>").strip() == "Un & deux\xa0!"


def test_retirer_html_ne_confond_pas_une_comparaison_avec_une_balise():
    assert N.retirer_html("5 < 6 et 7 > 3") == "5 < 6 et 7 > 3"


def test_retirer_html_entite_doublement_echappee():
    assert N.retirer_html("a &amp;nbsp; b") == "a \xa0 b"


def test_espaces():
    assert N.espaces("  a \n\t b\u200b  ") == "a b"
    assert N.espaces("") == ""
    assert N.espaces(None) is None


def test_borner():
    assert N.borner("court") == "court"
    long_ = N.borner("mot " * 200, 50)
    assert len(long_) <= 50 and long_.endswith("…") and " …" not in long_


def test_normaliser_texte_enchaine_les_transformations():
    assert N.normaliser_texte("<p>Découvrez l&rsquo;intégrale&nbsp;:</p>") == "Découvrez l’intégrale :"
    assert N.normaliser_texte("<b>Ã©t&eacute;</b>") == "été"


def test_vers_utc():
    assert N.vers_utc("2026-11-30T10:00:00+01:00") == datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
    assert N.vers_utc("2026-11-30T10:00:00") == datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    assert N.vers_utc("n'importe quoi") is None
    assert N.vers_utc(None) is None


def test_cle_titre_et_mots():
    assert N.cle_titre("L’Été, à Paris !") == "l ete a paris"
    assert N.mots(None) == []


def test_jaccard():
    assert N.jaccard(["a", "b"], ["a", "b"]) == 1.0
    assert N.jaccard(["a"], ["b"]) == 0.0
    assert abs(N.jaccard(["a", "b"], ["a", "c"]) - 1 / 3) < 1e-9
    assert N.jaccard([], []) == 0.0


def test_doublons_approx_respecte_le_seuil_et_la_fenetre():
    t0 = pd.Timestamp("2026-11-30T09:00:00Z")
    titre = "Le gouvernement annonce un plan pour la rénovation des écoles"
    dups = rules.doublons_approx([
        ("a", t0, N.mots(titre)),
        ("b", t0 + timedelta(hours=1), N.mots(titre.replace("écoles", "collèges"))),  # Jaccard 0,82
        ("c", t0 + timedelta(hours=2), N.mots("Tout autre sujet sans rapport avec le plan précédent")),
        ("d", t0 + timedelta(days=5), N.mots(titre)),  # hors fenêtre de 48 h
    ])
    assert dups == {"b": "a"}


def test_date_depuis_lien():
    from src.normalize import date_depuis_lien

    d = date_depuis_lien("https://www.leparisien.fr/oise-60/titre-29-11-2026-HHV6MFXLF5CD.php")
    assert (d.year, d.month, d.day) == (2026, 11, 29) and str(d.tz) == "UTC"
    assert date_depuis_lien("https://www.lemonde.fr/politique/article/2026/11/29/titre_123.html") is None
    assert date_depuis_lien("https://x.fr/titre-31-02-2026-ABC.php") is None  # date impossible
    assert date_depuis_lien(None) is None
