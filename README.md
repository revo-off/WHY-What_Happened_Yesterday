# WHY — What Happened Yesterday

Pipeline médaillon (bronze/silver/gold) des articles de la veille issus de flux RSS de presse française.

```bash
cp .env.example .env              # puis changer les mots de passe
docker compose up -d --build
python orchestration/cronicle/setup.py   # une fois : planifie la collecte toutes les 30 min dans Cronicle (idempotent)
```

La collecte tourne ensuite seule (service `ingest` + Cronicle, `restart: unless-stopped`) : items bruts JSON dans `data/bronze/<source>/`,
journaux JSON dans `logs/collecte.jsonl`, état des sources dans la table Postgres `sources`.

```bash
docker compose exec ingest python -m src.cli run          # lancer une collecte à la main (relançable : zéro doublon)
docker compose exec ingest python -m src.cli status       # état par source ; code 2 si au moins une dort
docker compose exec ingest python -m src.cli reactivate lemonde   # réveiller une source mise en sommeil (3 échecs de suite)
docker compose exec ingest python -m src.cli stats        # articles par source
```

Dès qu'une collecte est terminée, Cronicle lance le **contrôle qualité** (service `quality`, événement `qualite_donnees`) :
normalisation, règles d'exclusion R01–R11, `data/silver/articles_propres.parquet` + `rejets.parquet`, rapport
`rapports/qualite-AAAA-MM-JJ.md`, métriques sur `quality:8080/metrics` (scrapées par Prometheus), et **mail** si un contrôle

de données est faux. Parmi ces contrôles, deux portent sur le taux de rejet par source : un seuil absolu (80 % au plus) et une
règle intermédiaire qui alerte si ce taux bondit d'au moins 30 points entre la veille et le dernier jour de collecte (sources
d'au moins 10 articles chacun des deux jours ; réglages `TAUX_HAUSSE_*` dans
[config.py](services/quality/src/config.py)). Pour activer le mail, renseigner dans `.env` : `ALERT_MAIL_URL` (URL qui envoie le mail, reçoit un POST JSON
`{"to","subject","text"}`) et `ALERT_MAIL_TO`, puis `docker compose up -d quality`. Sans URL, aucun mail n'est envoyé.
Le notebook [qualite.ipynb](qualite.ipynb) affiche le même rapport avec ses graphiques.

```bash
docker compose exec quality python -c "from src import job; print(job.executer())"   # lancer un contrôle à la main
```

Après le contrôle qualité, Cronicle lance les **thèmes du jour** (service `themes`, événement `themes_du_jour`) :
embeddings des articles des dernières 24 h (en cache), regroupement HDBSCAN paramétré par
[config/clustering.yaml](config/clustering.yaml), nommage par mots-clés. Chaque run est tracé dans la table `runs`
(données, modèle, paramètres, métriques, artefacts sous `data/gold/<run_id>/`).

```bash
docker compose exec themes python -m src.job                                                   # lancer un run à la main
docker compose exec postgres psql -U why -d why -c "SELECT nom, taille, run_id FROM themes_courants ORDER BY taille DESC;"
```

| Service | URL |
|---|---|
| API FastAPI | http://localhost:8000/docs |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Cronicle | http://localhost:3012 (admin/admin, à changer) |
| Uptime Kuma | http://localhost:3001 |

Sources et état des flux : [config/sources.yml](config/sources.yml).

Docs : [données](docs/donnees.md) · [pièges des flux](docs/pieges_flux.md) · [qualité](docs/qualite.md). Sonde de santé : `GET http://ingest:8080/status` (503 si une source dort), à brancher dans Uptime Kuma.

Depuis le terminal PowerShell pour acceder à la base Postgres (mot de passe dans `.env`), puis taper les commandes SQL :
```bash
docker compose exec postgres psql -U why -d why
```

puis executer les commandes SQL suivantes pour voir les tables et les données :

```bash
\l                              -- lister les bases
\dt                             -- lister les tables (sources, schema_migrations)
\d sources                      -- structure de la table sources
SELECT id, actif, echecs_consecutifs, derniere_reussite, derniere_erreur FROM sources ORDER BY id;
SELECT * FROM schema_migrations;
\q                              -- quitter;
```
ou directement depuis le terminal PowerShell :

```bash
docker compose exec postgres psql -U why -d why -c "SELECT id, actif, echecs_consecutifs FROM sources;"
```