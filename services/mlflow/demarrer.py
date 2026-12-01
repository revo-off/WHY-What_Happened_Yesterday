"""Crée la base « mlflow » dans le Postgres du projet si besoin, puis lance le serveur MLflow.

POSTGRES_URL : URL de la base principale (celle qui existe déjà), par exemple postgresql://why:...@postgres:5432/why
"""
import os

import psycopg2

BASE = "mlflow"

url = os.environ["POSTGRES_URL"]
conn = psycopg2.connect(url)
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BASE,))
    if not cur.fetchone():
        cur.execute(f"CREATE DATABASE {BASE}")
        print(f"base {BASE} créée", flush=True)
conn.close()

# le pilote est nommé : selon la version de SQLAlchemy, « postgresql:// » seul en désigne un autre
backend = "postgresql+psycopg2://" + url.split("://", 1)[1].rsplit("/", 1)[0] + f"/{BASE}"

os.execvp("mlflow", [
    "mlflow", "server",
    "--host", "0.0.0.0", "--port", "5000",
    "--workers", "1",  # un pipeline toutes les 30 min : un processus suffit (environ 400 Mo au lieu de plus de 2 Go)
    "--backend-store-uri", backend,
    "--serve-artifacts", "--artifacts-destination", "/mlartifacts",
    # noms sous lesquels le serveur est appelé : réseau compose et machine hôte
    "--allowed-hosts", "mlflow:5000,localhost:5000,127.0.0.1:5000",
])
