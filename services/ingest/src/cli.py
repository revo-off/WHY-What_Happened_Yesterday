"""python -m src.cli {migrate|seed|run|status|reactivate <id>|stats}"""
import argparse
import os
import sys

import yaml

from . import collector, db

FEEDS = os.getenv("FEEDS_FILE", "/config/sources.yml")
ROOT = os.getenv("ARTICLES_DIR", "/articles_bruts")


def seed(conn, path=None):
    """Charge config/sources.yml dans la table. Idempotent ; ne touche jamais à l'état (actif, échecs, etag)."""
    with open(path or FEEDS, encoding="utf-8") as fh:
        feeds = [f for f in yaml.safe_load(fh)["feeds"] if f.get("url")]
    for f in feeds:
        conn.execute(
            "INSERT INTO sources (id, nom, url_flux) VALUES (%s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET nom = EXCLUDED.nom, url_flux = EXCLUDED.url_flux",
            (f["id"], f["name"], f["url"]),
        )
    return len(feeds)


def status(conn):
    """Affiche l'état de chaque source. Code retour 2 si au moins une source dort (pour alerter)."""
    rows = conn.execute(
        "SELECT id, actif, echecs_consecutifs, derniere_reussite, derniere_erreur, en_sommeil_depuis "
        "FROM sources ORDER BY actif, id"
    ).fetchall()
    for id_, actif, n, ok, err, since in rows:
        etat = "actif  " if actif else "SOMMEIL"
        reussite = f"{ok:%Y-%m-%d %H:%M}" if ok else "jamais"
        suffixe = "" if actif else f"  [{err}, depuis {since:%Y-%m-%d %H:%M}]"
        print(f"{etat} {id_:<16} echecs={n} derniere_reussite={reussite}{suffixe}")
    return 2 if any(not r[1] for r in rows) else 0


def stats(root=None):
    """Nombre d'articles bruts par source (on compte les fichiers)."""
    root = root or ROOT
    if os.path.isdir(root):
        for s in sorted(os.listdir(root)):
            path = os.path.join(root, s)
            if not os.path.isdir(path):  # ex. .gitkeep à la racine
                continue
            print(f"{s:<16} {sum(f.endswith('.json') for f in os.listdir(path))}")


def run_all(conn, root=None):
    """Un passage complet : migrations, sources du fichier de config, collecte. None si un autre run est en cours."""
    db.migrate(conn)  # un run sur une base neuve fonctionne sans étape préalable
    seed(conn)
    return collector.run(conn, root or ROOT)


def main(argv=None):
    p = argparse.ArgumentParser(prog="src.cli")
    p.add_argument("cmd", choices=["migrate", "seed", "run", "status", "reactivate", "stats"])
    p.add_argument("source", nargs="?")
    a = p.parse_args(argv)
    if a.cmd == "stats":
        stats()
        return 0
    with db.connect() as conn:
        if a.cmd == "migrate":
            print("migrations appliquées :", db.migrate(conn) or "aucune")
        elif a.cmd == "seed":
            print(f"{seed(conn)} sources chargées")
        elif a.cmd == "run":
            return 0 if run_all(conn) is not None else 1
        elif a.cmd == "status":
            return status(conn)
        elif a.cmd == "reactivate":
            if not a.source:
                p.error("reactivate demande un identifiant de source")
            n = conn.execute(
                "UPDATE sources SET actif = TRUE, echecs_consecutifs = 0, en_sommeil_depuis = NULL WHERE id = %s",
                (a.source,),
            ).rowcount
            print("réactivée" if n else "source inconnue")
            return 0 if n else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
