"""Accès Postgres : schéma, cache d'embeddings, traçage des runs, thèmes."""
import os
from datetime import timedelta
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(url=None):
    return psycopg.connect(url or os.environ["DATABASE_URL"], autocommit=True)


def init(conn):
    with conn.transaction():
        conn.execute(SCHEMA.read_text(encoding="utf-8"))


class CachePostgres:
    def __init__(self, conn):
        self.conn = conn

    def lire(self, cle, ids):
        cur = self.conn.execute(
            "SELECT article_id, texte_hash, vecteur FROM embeddings WHERE modele = %s AND article_id = ANY(%s)", (cle, ids))
        return {(i, h): v for i, h, v in cur}

    def ecrire(self, cle, lignes):
        with self.conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO embeddings (article_id, modele, texte_hash, vecteur) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING", [(i, cle, h, v) for i, h, v in lignes])


def ouvrir_run(conn, run_id, fin):
    conn.execute("INSERT INTO runs (run_id, fenetre_fin) VALUES (%s, %s)", (run_id, fin))


def noter(conn, run_id, **champs):
    """Complète la ligne du run au fil de l'eau : un run qui échoue garde ce qu'il savait déjà."""
    colonnes = ", ".join(f"{c} = %s" for c in champs)  # noms de colonnes écrits dans le code, jamais saisis
    valeurs = [Jsonb(v) if isinstance(v, dict) else v for v in champs.values()]
    conn.execute(f"UPDATE runs SET {colonnes} WHERE run_id = %s", (*valeurs, run_id))


def historique_derive(conn, version, fin, jours=31):
    """[(fenetre_fin, indicateurs)] des runs de production antérieurs de cette version, recalés compris."""
    cur = conn.execute(
        "SELECT fenetre_fin, controle->'derive'->'indicateurs' FROM runs "
        "WHERE statut = 'succes' AND NOT candidat AND version_registre = %s AND fenetre_fin < %s "
        "AND fenetre_fin >= %s AND controle->'derive'->'indicateurs' IS NOT NULL",
        (version, fin, fin - timedelta(days=jours)))
    return cur.fetchall()


def echec(conn, run_id, erreur):
    conn.execute("UPDATE runs SET statut = 'echec', erreur = %s, termine_le = now() WHERE run_id = %s", (erreur, run_id))


def publier(conn, run_id, themes, **champs):
    """Thèmes, affectations et passage en 'succes' dans une seule transaction : jamais de run à moitié écrit.
    `themes` : [{"nom", "mots_cles", "titre", "description", "titre_methode", "coherence", "mixte",
    "articles": [(id, source, titre, lien, publie_le)]}]."""
    with conn.transaction():
        for th in themes:
            theme_id = conn.execute(
                "INSERT INTO themes (run_id, nom, mots_cles, taille, titre, description, titre_methode, coherence, mixte) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (run_id, th["nom"], th["mots_cles"], len(th["articles"]), th["titre"], th["description"],
                 th["titre_methode"], th["coherence"], th["mixte"])).fetchone()[0]
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO articles_themes (run_id, article_id, theme_id, source, titre, lien, publie_le) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)", [(run_id, a[0], theme_id, *a[1:]) for a in th["articles"]])
        noter(conn, run_id, **champs)
        conn.execute("UPDATE runs SET statut = 'succes', termine_le = now() WHERE run_id = %s", (run_id,))
