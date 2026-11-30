"""Stockage brut : un fichier JSON par item sous articles_bruts/<source>/<id>.json.

L'identifiant est sha1(source + lien normalisé) : la clé naturelle (source, lien) est donc portée par le
nom de fichier, et un item déjà présent n'est jamais réécrit (idempotence sans base à synchroniser).
"""
import hashlib
import json
import os
from calendar import timegm
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

RESUME_MAX = 2000  # on borne : extraits, pas texte intégral
# Champs du payload qui sortent du périmètre (texte intégral, images, commentaires) ou sont dérivés.
PAYLOAD_DROP = {"content", "enclosures", "comments", "wfw_commentrss", "slash_comments", "summary_detail",
                "title_detail", "author_detail", "authors", "publisher_detail", "links"}


def normalize_url(url):
    """Minuscule sur schéma/hôte, sans fragment, sans utm_*, sans '/' final : deux écritures du même lien ne comptent qu'une fois."""
    if not url:
        return None
    s = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(s.query, keep_blank_values=True) if not k.lower().startswith("utm_")])
    return urlunsplit((s.scheme.lower(), s.netloc.lower(), s.path.rstrip("/") or "/", query, ""))


def item_id(source_id, link):
    return hashlib.sha1(f"{source_id}\n{link}".encode()).hexdigest()


def _iso(struct):
    return datetime.fromtimestamp(timegm(struct), tz=timezone.utc).isoformat() if struct else None


def _payload(entry):
    out = {}
    for k, v in entry.items():
        if k in PAYLOAD_DROP or k.endswith("_parsed") or k.startswith("media_"):
            continue
        out[k] = v
    return out


def build_item(source_id, entry, now):
    """Entrée feedparser -> item brut, ou None si inexploitable (ni lien ni guid)."""
    link = normalize_url(entry.get("link")) or entry.get("id") or entry.get("guid")
    if not link:
        return None
    resume = entry.get("summary")
    tags = [t.get("term") for t in entry.get("tags", []) if t.get("term")]
    return {
        "id": item_id(source_id, link),
        "source": source_id,
        "lien": link,
        "titre": entry.get("title"),
        "resume": resume[:RESUME_MAX] if resume else None,
        "publie_le": _iso(entry.get("published_parsed") or entry.get("updated_parsed")),
        "recupere_le": now.astimezone(timezone.utc).isoformat(),
        "rubrique": tags or None,
        "payload": _payload(entry),
    }


def write_item(root, item):
    """Écrit l'item s'il n'existe pas déjà. Renvoie True si écrit, False si ignoré (déjà là).

    Écriture atomique (tmp + rename) : une collecte interrompue ne laisse jamais de JSON tronqué.
    """
    directory = os.path.join(root, item["source"])
    path = os.path.join(directory, f"{item['id']}.json")
    if os.path.exists(path):
        return False
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(item, fh, ensure_ascii=False, default=str)
    os.replace(tmp, path)
    return True
