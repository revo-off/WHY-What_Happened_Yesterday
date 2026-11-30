"""Connexion Postgres et migrations versionnées (migrations/NNN_nom.sql, appliquées dans l'ordre)."""
import os
import re
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(os.getenv("MIGRATIONS_DIR", Path(__file__).resolve().parent.parent / "migrations"))
_NAME = re.compile(r"^(\d{3})_[\w-]+\.sql$")


def connect(url=None):
    return psycopg.connect(url or os.environ["DATABASE_URL"], autocommit=True)


def migrate(conn, directory=MIGRATIONS_DIR):
    """Applique les migrations pas encore passées. Chacune dans sa transaction. Renvoie les versions appliquées."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT PRIMARY KEY, applique_le TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for path in sorted(Path(directory).glob("*.sql")):
        m = _NAME.match(path.name)
        if not m:
            raise ValueError(f"nom de migration invalide : {path.name} (attendu NNN_nom.sql)")
        if m.group(1) in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (m.group(1),))
        applied.append(m.group(1))
    return applied
