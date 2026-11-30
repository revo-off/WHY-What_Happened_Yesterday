"""Normalisation : une fonction pure par transformation (chacune est testée dans tests/test_normalize.py)."""
import html
import re

import pandas as pd
import unicodedata
from datetime import datetime, timezone

from . import config as C

# Signes d'un texte UTF-8 lu à tort en cp1252/latin-1 (« Ã© »), ou d'un caractère de remplacement (U+FFFD).
MOJIBAKE = re.compile("Ã.|â€.|Â.|ï¿½|\ufffd")


def corriger_encodage(s):
    """Répare « Ã© » -> « é ». Inchangé si le texte est sain ou non réparable."""
    if not isinstance(s, str) or not MOJIBAKE.search(s):
        return s
    for enc in ("cp1252", "latin-1"):
        try:
            fixed = s.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if len(fixed) < len(s):
            return fixed
    return s


def retirer_html(s):
    """Retire les balises, puis décode les entités (&nbsp; &amp; &rsquo;...), même doublement échappées."""
    if not isinstance(s, str) or not s:
        return s
    s = re.sub(r"</?[a-zA-Z][^>]*>", " ", s)
    for _ in range(2):
        s = html.unescape(s)
    return s


def espaces(s):
    """Espaces insécables/multiples/retours -> un espace ; caractères de largeur nulle retirés ; bords rognés."""
    if not isinstance(s, str) or not s:
        return s
    s = re.sub("[\u200b\u200c\u200d\ufeff]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def borner(s, n=None):
    """Tronque à n caractères au dernier mot entier, avec « … »."""
    n = n or C.EXTRAIT_MAX
    if not isinstance(s, str) or len(s) <= n:
        return s
    return s[: n - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def normaliser_texte(s):
    return espaces(retirer_html(corriger_encodage(s)))


def vers_utc(s):
    """Date ISO -> datetime UTC (sans fuseau : lue comme UTC). None si illisible."""
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def mots(s):
    """Mots d'un titre : minuscules, sans accents ni ponctuation (pour comparer deux titres)."""
    s = unicodedata.normalize("NFKD", (s or "").casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).split()


def cle_titre(s):
    return " ".join(mots(s))


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 0.0


_DATE_LIEN = re.compile(r"-(\d{2})-(\d{2})-(\d{4})-[A-Za-z0-9]+\.php(?:[?#].*)?$")


def date_depuis_lien(lien):
    """Date (jour seul, minuit UTC) lue dans le lien fourni par le flux, ex. «...-30-11-2026-ZKSV.php» (Le Parisien).
    On lit l'URL déjà dans le flux, on ne visite aucune page. None si le motif est absent ou la date impossible."""
    m = _DATE_LIEN.search(lien) if isinstance(lien, str) else None
    if not m:
        return None
    try:
        return pd.Timestamp(year=int(m[3]), month=int(m[2]), day=int(m[1]), tz="UTC")
    except ValueError:
        return None
