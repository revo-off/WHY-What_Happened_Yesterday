# WHY — What Happened Yesterday

Pipeline médaillon des articles de presse française de la veille (flux RSS) : **bronze** (JSON bruts) → **silver** (articles propres) → **gold** (thèmes).

## Démarrer

```bash
cp .env.example .env                    # puis changer les mots de passe
docker compose up -d --build            # tous les services
python infra/cronicle/setup.py          # planifie la chaîne dans Cronicle (idempotent, à relancer après un changement)
docker compose ps                       # tout doit être "healthy"
```

```bash
docker compose down                     # arrêter (les données restent)
docker compose logs -f themes           # suivre un service (ingest, quality, themes, cronicle…)
docker compose up -d --build quality    # reconstruire et relancer un seul service
```

## Lancer la chaîne à la main

Dans l'ordre (c'est ce que fait Cronicle) :

```bash
docker compose exec ingest  python -m src.cli run                        # 1. collecte  -> data/bronze
docker compose exec quality python -c "from src import job; print(job.executer())"   # 2. qualité -> data/silver, data/rapports
docker compose exec themes  python -m src.job                            # 3. thèmes    -> data/gold, Postgres
```

Autres commandes utiles :

```bash
docker compose exec ingest python -m src.cli status        # état des sources (code 2 si l'une dort)
docker compose exec ingest python -m src.cli reactivate lemonde
docker compose exec ingest python -m src.cli stats         # articles par source
docker compose exec postgres psql -U why -d why -c "SELECT titre, taille, mixte FROM themes_courants ORDER BY taille DESC;"
```

## Cronicle

Interface : http://localhost:3012 (admin / admin, à changer). Le planning est dans [infra/cronicle/setup.py](infra/cronicle/setup.py),
pas dans l'interface : modifier le fichier puis relancer `python infra/cronicle/setup.py`.

| Événement | Quand | Appelle |
|---|---|---|
| `collecte_rss` | toutes les 30 min (:00 et :30) | `ingest` → `POST /run` |
| `qualite_donnees` | après la collecte | `quality` → `POST /run` |
| `themes_du_jour` | après la qualité | `themes` → `POST /run` |

Lancer tout de suite : Cronicle → *Schedule* → `collecte_rss` → **Run Now** (les deux suivants s'enchaînent seuls). Un job est rouge
si le service répond `"ok": false` (contrôle de données faux, run en échec).

## Organisation

```
config/      sources.yml (flux RSS), clustering.yaml (réglages proposés des thèmes), evaluation.yaml (seuils, dérive)
eval/        fenêtre figée et échantillon relu (versionnés)
data/        bronze/ silver/ gold/ rapports/          (produit par le pipeline, non versionné)
logs/        journaux du pipeline (collecte, qualité, thèmes)
infra/       prometheus/ grafana/ cronicle/setup.py
notebooks/   qualite.ipynb
services/    api/ ingest/ mlflow/ quality/ themes/    (un dossier = une image Docker + ses tests)
```

## Adresses

| Service | URL |
|---|---|
| API | http://localhost:8000/docs |
| MLflow | http://localhost:5000 |
| Cronicle | http://localhost:3012 |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Uptime Kuma | http://localhost:3001 |

## Modèle : versions, évaluation et dérive (MLflow)

Interface : http://localhost:5000. Seuils et règle de revue dans [config/evaluation.yaml](config/evaluation.yaml),
mode d'emploi dans [docs/mlops.md](docs/mlops.md#registre-de-versions), fiche du modèle dans
[docs/fiche-modele.md](docs/fiche-modele.md). Promotion et retour arrière : workflow
[promotion.yml](.github/workflows/promotion.yml).

```bash
docker compose exec themes python -m src.registre courante      # quelle version tourne, avec quels paramètres ?
docker compose exec themes python -m src.evaluation evaluer     # code 0 réussi, 1 échec, 2 incomplet
docker compose exec postgres psql -U why -d why -c "SELECT run_id, version_registre, verdict, publie, controle->>'raison' AS raison FROM runs ORDER BY lance_le DESC LIMIT 5;"
```

## Mail d'alerte (optionnel)

Dans `.env` : `RESEND_API_KEY`, `ALERT_MAIL_FROM`, `ALERT_MAIL_TO`, puis `docker compose up -d quality`. Sans clé, aucun mail.

## Tests

```bash
cd services/quality && pytest            # idem ingest, themes, api
```

Les tests avec base (`ingest`, `themes`) demandent `TEST_DATABASE_URL` vers une base **jetable** (ils suppriment des tables) :

```bash
docker run -d --rm --name why-test-pg -p 55432:5432 -e POSTGRES_PASSWORD=test -e POSTGRES_DB=why_test postgres:16-alpine
TEST_DATABASE_URL=postgresql://postgres:test@localhost:55432/why_test pytest
```

## Détails

- **Titres des thèmes** : groupes de mots tirés des articles, sans LLM — [titres.py](services/themes/src/titres.py), seuils dans [config/clustering.yaml](config/clustering.yaml).
- **Comparer des regroupements** : [services/themes/comparer.py](services/themes/comparer.py) (`docker compose run --rm themes bash`, puis `python comparer.py --help`).
- **Règles de qualité R01–R11** : [rules.py](services/quality/src/rules.py) ; rapport quotidien dans `data/rapports/`.
