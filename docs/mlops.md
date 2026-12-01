# MLOps : les thèmes du jour

## En bref

Après chaque collecte (toutes les 30 min), Cronicle enchaîne `collecte_rss` → `qualite_donnees` → `themes_du_jour`.
Le service [`themes`](../services/themes/) prend les articles propres des dernières 24 h, les vectorise, les regroupe,
nomme les groupes et enregistre le tout. Chaque exécution, réussie ou non, laisse une ligne dans la table `runs`.

```bash
docker compose up -d --build
python orchestration/cronicle/setup.py                  # une fois : crée les trois événements
docker compose exec themes python -m src.job            # un run à la main
```

## Modèle et paramètres

| Élément | Choix |
|---|---|
| Embeddings | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384 dimensions, CPU, via `fastembed` 0.9.1 |
| Révision des poids | `faf4aa422582` (notée dans `runs.modele_version`) |
| Texte vectorisé | titre + extrait |
| Regroupement | HDBSCAN (scikit-learn), `min_cluster_size=3`, `min_samples=2`, `leaf` |
| Nommage | c-TF-IDF : mots fréquents dans le thème et rares ailleurs, mots vides français retirés ; le nom = 3 premiers mots |
| Fenêtre | 24 h glissantes jusqu'à l'heure du run |

Les paramètres sont dans [config/clustering.yaml](../config/clustering.yaml), relu à chaque run et recopié dans
`runs.parametres`. Modifier le fichier ne demande pas de reconstruire l'image.

**Versions.** Les poids sont intégrés à l'image Docker à la construction : ils ne changent pas d'un run à l'autre.
La révision n'est pas épinglée dans le Dockerfile, une reconstruction peut donc en prendre une plus récente. Elle serait
alors visible dans `runs.modele_version`, et le cache d'embeddings, indexé par révision, serait recalculé.
`runs.versions` garde les versions des bibliothèques et l'empreinte du code (`code_sha256`).

## Ce que trace un run

| Quoi | Où |
|---|---|
| Données : fenêtre, nombre d'articles, SHA-256 de l'entrée | `runs.fenetre_debut`, `fenetre_fin`, `nb_articles`, `hash_entree` |
| Modèle et version | `runs.modele`, `modele_version`, `versions` |
| Paramètres | `runs.parametres` |
| Résultat du contrôle qualité qui précède | `runs.qualite` |
| Métriques : thèmes, taille médiane et maximale, part de bruit, silhouette, cache | `runs.metriques` |
| Artefacts : chemin et SHA-256 | `runs.artefacts` |
| Thèmes et affectations | tables `themes`, `articles_themes` |
| Statut et raison d'un échec | `runs.statut`, `runs.erreur` |

Fichiers de chaque run, dans `data/gold/<run_id>/` (en local, non versionnés) : `entree.parquet`,
`affectations.parquet` (tous les articles, bruit = -1), `themes.json`, `run.json`.

La **silhouette** est calculée en distance cosinus, sur les seuls articles classés (bruit exclu).

## Où lire les runs

```bash
docker compose exec postgres psql -U why -d why
```

```sql
-- les derniers runs
SELECT run_id, statut, nb_articles, left(hash_entree, 12) AS hash,
       metriques->>'nb_themes' AS themes, metriques->>'part_bruit' AS bruit, metriques->>'silhouette' AS silhouette, erreur
FROM runs ORDER BY lance_le DESC LIMIT 10;

-- les thèmes du jour et le run qui les a produits
SELECT run_id, theme_id, nom, taille FROM themes_courants ORDER BY taille DESC;

-- les articles des thèmes du jour
SELECT c.nom, a.source, a.titre FROM themes_courants c
JOIN articles_themes a USING (theme_id) ORDER BY c.taille DESC, c.theme_id;
```

`themes_courants` désigne le run réussi dont la fenêtre est la plus récente. Un run en échec ne remplace pas les thèmes.
Journal texte : `logs/themes.jsonl`. Dans Cronicle (http://localhost:3012), le job est rouge si le run échoue.

## Rejouer un run

`entree.parquet` contient exactement les articles vus par le run :

```bash
docker compose exec themes sh -c 'mkdir -p /tmp/rejeu && cp /data/gold/<run_id>/entree.parquet /tmp/rejeu/articles_propres.parquet && SILVER_DIR=/tmp/rejeu python -m src.job --fin <fenetre_fin>'
```

Le rejeu est un nouveau run. Même `hash_entree`, mêmes paramètres et mêmes versions doivent donner les mêmes métriques
(vérifié le 30/11/2026 : 586 articles, même hash, 62 thèmes, bruit 0,5154, silhouette 0,3543).

## Les thèmes du jour (relevé du 30/11/2026)

Run **`20261130T154519Z-d3f354`**, lancé par le pipeline. D'autres runs ont lieu toutes les 30 min : la vue
`themes_courants` donne toujours le dernier.

- Fenêtre : du 29/11 16:45 au 30/11 16:45 (heure de Paris), 586 articles, hash `13a58518be8c…`
- 62 thèmes, taille médiane 4, taille maximale 11, bruit 51,5 %, silhouette 0,354
- Contrôle qualité précédent : réussi

| Thème (nom automatique) | Articles |
|---|---|
| retraites · réforme · marine | 11 |
| absolue · majorité · sièges | 10 |
| mouvement · parents · jeunes | 9 |
| viols · sexuelles · agressions | 9 |
| wagon · marion · fouilles | 9 |
| alimentation · associations · durable | 8 |
| apologie · hassan · terrorisme | 7 |
| laure · zacchello · juret | 7 |
| nicolas · sarkozy · appel | 7 |
| xi · jinping · kim | 7 |

## Pourquoi HDBSCAN

Essai sur les mêmes vecteurs : 339 articles, fenêtre de 24 h finissant le 30/11 à 15:00 UTC.

| Approche | Thèmes | Taille médiane | Bruit | Silhouette |
|---|---|---|---|---|
| KMeans, k=15 | 15 | 24 | 0 % | 0,14 |
| KMeans, k=40 | 40 | 8 | 0 % | 0,14 |
| **HDBSCAN, 3 / 2, `leaf`** | 37 | 4 | 45 % | 0,29 |
| HDBSCAN, 3 / 2, `eom` | 32 | 4 | 37 % | 0,34 |
| BERTopic, réglages par défaut | 5 | 26 | 2 % | non mesurée |
| BERTopic, multilingue, taille min. 3, graine 0 / 1 | 29 / 28 | 7 / 8 | 11 % / 14 % | non mesurée |

Les silhouettes ne se comparent pas directement : HDBSCAN exclut le bruit, la partie la plus difficile à classer.

Ce que montrent les sorties :

- **KMeans** impose le nombre de groupes et classe tout. Exemple (k=15) : la cyberattaque du CHU de Bordeaux, la
  vaccination contre la grippe et un procès pour viols dans le même groupe.
- **BERTopic** par défaut met 253 articles sur 339 dans un groupe fourre-tout (« après, france, français »). Mieux réglé,
  il laisse peu de bruit mais mélange : natation avec le rugby, télescope Hubble avec la guerre en Ukraine. Les groupes
  changent aussi avec la graine, et il ajoute des dépendances lourdes.
- **HDBSCAN** trouve seul le nombre de groupes et laisse de côté les articles isolés. Les grands thèmes lus sont les plus
  homogènes. Son prix : près d'un article sur deux n'a pas de thème.

`leaf` est préféré à `eom` malgré une silhouette plus basse : `eom` produit de gros groupes (30 articles) plus larges.
Ce choix repose sur une lecture rapide des plus grands thèmes, pas sur une évaluation : c'est l'objet du TD 6.

## Limites connues

- Le modèle tronque le texte à 128 tokens : la fin des extraits longs ne compte pas.
- Le bruit dépasse 50 % sur le relevé du jour.
- Les noms sont des mots-clés, parfois peu parlants (« absolue · majorité · sièges » pour les élections en Espagne).
  Un même événement peut être coupé en plusieurs thèmes (deux thèmes sur ces élections).
- Le Parisien : la date vient du lien, sans heure (minuit UTC). Un article publié tard la veille sort trop tôt de la fenêtre.
- `--fin` filtre le silver actuel. Pour retrouver exactement une entrée passée, partir de `entree.parquet`.
- Aucune purge : environ 300 Ko par run dans `data/gold/`, soit près de 15 Mo par jour à 48 runs.

## Relecture manuelle (matière du TD 6)

Deux journées à relire à la main.

| Jour | `run_id` | Ce qui est bon | Ce qui est absurde | Hypothèse sur pourquoi |
|---|---|---|---|---|
| Jour 1 | | | | |
| Jour 2 | | | | |

Question ouverte : qu'est-ce qu'un « bon » regroupement ?
