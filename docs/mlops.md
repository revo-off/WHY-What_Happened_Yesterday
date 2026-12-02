# MLOps : les thèmes du jour

## En bref

Après chaque collecte (toutes les 30 min), Cronicle enchaîne `collecte_rss` → `qualite_donnees` → `themes_du_jour`.
Le service [`themes`](../services/themes/) prend les articles propres des dernières 24 h, les vectorise, les regroupe,
nomme les groupes et enregistre le tout. Chaque exécution, réussie ou non, laisse une ligne dans la table `runs`.

```bash
docker compose up -d --build
python infra/cronicle/setup.py                          # une fois : crée les trois événements
docker compose exec themes python -m src.job            # un run à la main
```

La [fiche modèle](fiche-modele.md) résume l'usage prévu, les données, les résultats et les limites.

## Modèle et paramètres

| Élément | Choix |
|---|---|
| Embeddings | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384 dimensions, CPU, via `fastembed` 0.9.1 |
| Révision des poids | `faf4aa422582` (notée dans `runs.modele_version`) |
| Texte vectorisé | titre + extrait |
| Regroupement | HDBSCAN (scikit-learn), `min_cluster_size=3`, `min_samples=2`, `leaf` |
| Nommage | c-TF-IDF : mots fréquents dans le thème et rares ailleurs, mots vides français retirés ; le nom = 3 premiers mots |
| Fenêtre | 24 h glissantes jusqu'à l'heure du run |

Le pipeline applique le modèle **champion** du [registre MLflow](#registre-de-versions) et recopie ses paramètres dans
`runs.parametres`. [config/clustering.yaml](../config/clustering.yaml) sert à proposer une nouvelle version : le
modifier ne change rien en production tant qu'elle n'est pas promue.

**Poids.** Ils sont intégrés à l'image Docker à la construction : ils ne changent pas d'un run à l'autre. La révision
n'est pas épinglée dans le Dockerfile, une reconstruction peut donc en prendre une plus récente. Les runs échouent alors
tant qu'une version avec ces poids n'est pas promue (voir le [registre](#registre-de-versions)).
`runs.versions` garde les versions des bibliothèques et l'empreinte du code (`code_sha256`).

## Ce que trace un run

| Quoi | Où |
|---|---|
| Données : fenêtre, nombre d'articles, SHA-256 de l'entrée | `runs.fenetre_debut`, `fenetre_fin`, `nb_articles`, `hash_entree` |
| Modèle et version | `runs.modele`, `modele_version`, `versions` |
| Paramètres | `runs.parametres` |
| Version du modèle, essai d'une candidate, run MLflow | `runs.version_registre`, `candidat`, `mlflow_run_id` |
| Verdict et son détail, publication | `runs.verdict`, `controle`, `publie` |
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

`themes_courants` désigne le run réussi **et publié** dont la fenêtre est la plus récente. Un run en échec, recalé ou
candidat ne remplace pas les thèmes.
Journal texte : `logs/themes.jsonl`. Dans Cronicle (http://localhost:3012), le job est rouge si le run échoue.

## Rejouer un run

`entree.parquet` contient exactement les articles vus par le run :

```bash
docker compose exec themes sh -c 'mkdir -p /tmp/rejeu && cp /data/gold/<run_id>/entree.parquet /tmp/rejeu/articles_propres.parquet && SILVER_DIR=/tmp/rejeu python -m src.job --fin <fenetre_fin>'
```

Le rejeu est un nouveau run, calculé avec le champion **actuel**. Même `hash_entree`, mêmes paramètres et mêmes
versions doivent donner les mêmes métriques (vérifié le 30/11/2026 : 586 articles, même hash, 62 thèmes,
bruit 0,5154, silhouette 0,3543).

## MLflow

Serveur : service `mlflow` du Compose, interface http://localhost:5000 (sans authentification, ouverte à la seule machine
hôte). Il garde ses données dans la base `mlflow` du Postgres du projet et ses artefacts dans le volume `mlartifacts`.

| Expérience | Un run par | Contenu |
|---|---|---|
| `why_themes_runs` | run du pipeline | paramètres, métriques, `drift_*`, tags `verdict` et `drift_verdict`, `evaluation.yaml`, `controle.json` |
| `why_themes_evaluation` | évaluation hors ligne | métriques, verdict, `echantillon_relu.json`, CSV, fenêtre figée, règle |

## Registre de versions

Le registre est le Model Registry de MLflow, modèle `why_themes`.

### Ce qu'est une version

Le regroupement n'a pas de poids appris par le projet. Une version réunit :

| Contenu (fichier `version.json` du modèle) | Rôle |
|---|---|
| `parametres` | tout `clustering.yaml` au moment de la création : c'est ce que le pipeline applique |
| `modele` | embeddings : nom, révision des poids, version de `fastembed` |
| `reference` | répartitions et mesures du run créateur, point de comparaison de la dérive |

Le **code** n'est pas dans la version : il vient de l'image Docker. Son empreinte est dans `runs.versions` pour chaque
run. Revenir à une version ancienne ne ramène donc pas l'ancien code.

**Numérotation et immuabilité.** MLflow numérote (1, 2, 3…). Le contenu d'une version n'est jamais modifié : tout
changement de paramètres, de poids ou de référence crée une nouvelle version. Seuls ses tags, ses alias et sa
description évoluent. Rien n'empêche techniquement de supprimer une version dans l'interface : ne pas le faire.

### Alias et tags

| Alias | Rôle |
|---|---|
| `champion` | la version en service ; le pipeline charge `models:/why_themes@champion`, sans numéro |
| `precedent` | la version en service avant la dernière promotion : cible du retour arrière |
| `candidat` | la dernière version essayée, pas encore promue |

Une version sans alias est **retirée** : conservée, remise en service possible. Les « stages » de MLflow, dépréciés, ne
sont pas utilisés.

| Tag de version | Contenu |
|---|---|
| `verdict` | verdict du run qui l'a créée |
| `pg_run_id` | ce run dans la table `runs` |
| `evaluation`, `evaluation_run_id` | dernier verdict d'évaluation et son run (absents si jamais évaluée) |
| `promue_le`, `par_qui` | dernière promotion |
| `promotion_<horodatage>` | une trace par promotion : qui, quand |

### Quelle version tourne ce matin, et avec quels paramètres ?

```bash
docker compose exec themes python -m src.registre courante
```

La même réponse en une requête SQL, sur la base `mlflow` :

```sql
SELECT a.version, p.key AS parametre, p.value AS valeur
FROM registered_model_aliases a
JOIN model_versions v ON v.name = a.name AND v.version = a.version
JOIN params p ON p.run_uuid = v.run_id
WHERE a.name = 'why_themes' AND a.alias = 'champion'
ORDER BY p.key;
```

```bash
docker compose exec postgres psql -U why -d mlflow    # puis coller la requête
```

`python -m src.registre liste` montre toutes les versions avec leurs alias.

### Traçabilité : d'un thème à sa version

| Étape | Où |
|---|---|
| thème affiché → run | `themes_courants.run_id` |
| run → version appliquée | `runs.version_registre` (base `why`) |
| run → entrée exacte | `runs.hash_entree`, `data/gold/<run_id>/entree.parquet` |
| run → bibliothèques et code | `runs.versions` |
| run → trace MLflow | `runs.mlflow_run_id` |
| version → run créateur | tag `pg_run_id` |

```sql
-- base why : quelle version a produit les thèmes du jour ?
SELECT r.run_id, r.version_registre, r.verdict, r.hash_entree, r.versions->>'code_sha256' AS code
FROM runs r WHERE r.run_id = (SELECT run_id FROM themes_courants LIMIT 1);
```

Les runs antérieurs à l'intégration de MLflow (01/12/2026) n'ont ni version ni verdict.

### État du registre au 01/12/2026, 15:55 UTC

Photo datée : la commande `liste` fait foi.

| Version | Alias | Promue le (UTC) | Par | Run créateur | Verdict | Évaluation |
|---|---|---|---|---|---|---|
| 1 | `champion` | 01/12/2026 15:49:03 | amorçage automatique | `20261201T154847Z-0cbc0e` | `valide` | aucune |

### Conservation

Le registre vit dans la base `mlflow` du Postgres et dans le volume `mlartifacts`. **Aucune sauvegarde n'est en place** et
`docker compose down -v` efface les deux. L'interface est sans authentification.

## Cycle de vie des modèles

```mermaid
stateDiagram-v2
    [*] --> champion : premier run valide (amorçage)
    [*] --> candidat : src.job --candidat
    candidat --> champion : promotion
    champion --> precedent : une autre version est promue
    precedent --> champion : retour arrière
    precedent --> retiree : promotion suivante
    retiree --> champion : promotion
```

| Étape | Condition | Commande | Trace |
|---|---|---|---|
| 1. Motif | revue, run recalé, nouveaux paramètres ou poids | — | verdict du run, PR |
| 2. Candidate | un champion existe | `src.job --candidat` | version, alias `candidat`, run non publié |
| 3. Évaluation | échantillon relu | `src.evaluation evaluer --version candidat` | run d'évaluation, tag `evaluation` |
| 4. Promotion | voir les règles ci-dessous | `src.promotion` ou `src.registre promouvoir` | alias, tags de promotion |
| 5. Service | run suivant (toutes les 30 min) | automatique | `runs.version_registre` |
| 6. Supervision | chaque run | automatique | verdict, métriques `drift_*` |
| 7. Retour arrière | la version en service déçoit | `src.registre retour` | alias, tags de promotion |
| 8. Retrait | remplacée deux fois | automatique (perte des alias) | version conservée |

Les commandes se lancent avec `docker compose exec themes python -m …`.

### Règles de promotion

| Voie | Run de la version `valide` | Évaluation exigée |
|---|---|---|
| Amorçage (première version) | oui | **aucune** |
| `src.promotion` (utilisé par la CI) | oui | `reussi` |
| `src.registre promouvoir` (manuel) | oui, sauf `--forcer` | pas `echec`, sauf `--forcer` ; absente ou `incomplet` acceptées |
| `src.registre retour` | non vérifié | non vérifiée |

```bash
# 1. modifier config/clustering.yaml (sans effet sur la production), puis essayer
docker compose exec themes python -m src.job --candidat
# 2 et 3. évaluer et promouvoir seulement si tous les seuils passent
docker compose exec themes python -m src.promotion candidat --par "Prénom Nom"
# voie manuelle, avec un numéro de version
docker compose exec themes python -m src.registre promouvoir 2 --par "Prénom Nom"
```

Un run **échoue**, et les thèmes précédents restent, si le serveur MLflow est injoignable ou si les embeddings chargés
diffèrent de ceux du champion (image reconstruite avec d'autres poids, `fastembed` mis à jour). Dans le second cas, aucun
run ne repasse avant la promotion d'une version créée avec la nouvelle image.

### Quand créer une nouvelle version

| Déclencheur | Signal | Réponse |
|---|---|---|
| Dérive installée | verdict `revue` | revue, puis nouveaux paramètres ou nouvelle référence |
| Résultat hors bornes | verdict `recale` | chercher la cause (collecte, qualité) avant de toucher au modèle |
| Évaluation sous un seuil | verdict `echec` | régler les paramètres |
| Changement voulu | PR sur `clustering.yaml` | circuit normal |
| Nouveaux poids ou bibliothèque | runs en échec « embeddings différents » | version avec la nouvelle image |

Aucun de ces déclencheurs ne crée de version tout seul : la décision reste humaine.

### Journal du cycle de vie

| Date (UTC) | Événement | Version | Par | Preuve |
|---|---|---|---|---|
| 01/12/2026 15:49:03 | enregistrement et promotion | 1 | amorçage automatique | run `20261201T154847Z-0cbc0e`, MLflow `63c870b42dad455ebb15e304bbc7411e` |

À compléter à chaque promotion et retour arrière.

### Ce qui est automatique, ce qui ne l'est pas

| Automatique | Manuel aujourd'hui |
|---|---|
| contrôle et verdict de chaque run | relecture de l'échantillon |
| blocage d'un run recalé | création d'une candidate |
| amorçage de la première version | lancement du workflow de promotion |
| application du champion au run suivant | décision et lancement d'un retour arrière |
| tests du circuit à chaque PR (une fois le code poussé) | déploiement d'un changement de code (`docker compose up -d --build`) |

## Nouvelle version automatique

Après chaque run normal, [auto.py](../services/themes/src/auto.py) compare la configuration (paramètres de
`clustering.yaml`, poids d'embeddings, code) à celles déjà connues. Des articles différents ne créent pas de version.

1. Configuration nouvelle et fenêtre d'au moins `min_articles` : un run `--candidat` enregistre une version.
2. Elle est évaluée sur l'échantillon relu ; le champion aussi, si la candidate réussit.
3. Elle devient `champion` seulement si son run est `valide`, si elle **passe tous les seuils** et, quand le champion
   les passe aussi, si son F1 le dépasse d'au moins `marge_f1`.

La décision est notée dans le tag `decision_auto` de la version et dans le journal (`themes_promotion`). Chaque
configuration n'est jugée qu'une fois : après avoir complété l'échantillon ou changé un seuil, promouvoir par la CI ou à
la main. Un échec de cette étape (`themes_promotion_erreur`) n'annule pas le run.

Réglage : section `promotion_auto` de [evaluation.yaml](../config/evaluation.yaml) (`active: false` pour couper).
Après une modification du code, reconstruire l'image : `docker compose up -d --build themes`. Après une promotion,
`config/clustering.yaml` correspond au champion ; après un retour arrière, l'aligner à la main.

## Promotion par la CI et retour arrière

Le workflow [promotion.yml](../.github/workflows/promotion.yml) se lance à la main : GitHub → Actions → « Promotion du
modèle » → *Run workflow*, depuis `main`.

| Entrée | Valeurs |
|---|---|
| `action` | `promouvoir` ou `retour` |
| `version` | numéro ou `candidat` (pour `promouvoir`) |

1. Job **verifier** (runner GitHub) : test du retour arrière et seuils sur l'échantillon versionné.
2. Job **appliquer** (runner auto-hébergé), seulement si le premier passe :
   - `promouvoir` : [promotion.py](../services/themes/src/promotion.py) évalue la version et ne déplace l'alias
     `champion` que si le verdict est **`reussi`**. `echec` et `incomplet` sont refusés, de même qu'une version dont le
     run n'est pas `valide`. La CI n'a pas d'option pour passer outre ;
   - `retour` : l'alias `champion` revient à la version `precedent` ;
   - dans les deux cas, la fiche modèle est recopiée dans la description de la version en service.

Le pipeline charge `models:/why_themes@champion` : le run suivant applique le changement, sans reconstruction.

**Tant que l'échantillon n'a pas 200 lignes relues, toute promotion par la CI est refusée.** La promotion manuelle
(`python -m src.registre promouvoir`) reste possible, et la version 1 est promue automatiquement.

**Retour arrière testé.** [test_promotion.py](../services/themes/tests/test_promotion.py) promeut trois versions, revient
en arrière, puis vérifie que `models:/why_themes@champion` charge la version N-1 : alias, paramètres et prédictions. Il
tourne à chaque PR et avant chaque action du workflow. Un second retour remet la version qu'on venait de quitter.

### Procédure de retour arrière

1. Constater : `python -m src.registre liste` (une version porte-t-elle `precedent` ?).
2. Revenir, par le workflow (`action = retour`) ou à la main :
   ```bash
   docker compose exec themes python -m src.registre retour --par "Prénom Nom"
   ```
3. Contrôler sans attendre : `docker compose exec themes python -m src.job`, puis vérifier `version_registre` et
   `verdict`.
4. Aligner `config/clustering.yaml` sur la version remise en service (cohérence du dépôt, sans effet sur la production).
5. Noter l'événement dans le [journal](#journal-du-cycle-de-vie).

Limites : sans version `precedent`, la commande refuse. Le retour ne ramène ni le code ni les poids : si la version
précédente utilise d'autres embeddings, redéployer d'abord l'ancienne image.

### Exercice de retour arrière sur le registre réel

**État au 01/12/2026 : pas encore exécuté** (le registre ne contient que la version 1). Seul le test automatisé,
sur un MLflow temporaire, a été exécuté.

Procédure d'exercice, sans modifier de fichier du dépôt (la version 2 utilise la sélection `eom`) :

```powershell
docker compose exec themes sh -c 'sed s/method:\ leaf/method:\ eom/ /config/clustering.yaml > /tmp/essai.yaml && CLUSTERING_FILE=/tmp/essai.yaml python -m src.job --candidat'
docker compose exec themes python -m src.registre promouvoir 2 --par "Prénom Nom"
docker compose exec themes python -m src.job
docker compose exec themes python -m src.registre retour --par "Prénom Nom"
docker compose exec themes python -m src.job
docker compose exec postgres psql -U why -d why -c "SELECT run_id, version_registre, candidat, verdict, publie, metriques->>'nb_themes' AS themes FROM runs ORDER BY lance_le DESC LIMIT 3;"
```

La production sert la version 2 entre la promotion et le retour. Remplacer `2` si la candidate reçoit un autre numéro.

| Étape | Date (UTC) | `run_id` | `version_registre` | Verdict | Thèmes |
|---|---|---|---|---|---|
| candidate | | | | | |
| run après promotion | | | | | |
| run après retour | | | | | |

### Mise en place du runner (une fois)

Un runner GitHub ne peut pas joindre le MLflow de la machine qui héberge la pile.

1. GitHub → *Settings* → *Actions* → *Runners* → *New self-hosted runner*, puis suivre les commandes sur cette machine
   (Windows) en ajoutant l'étiquette `why`.
2. Le compte du runner doit pouvoir lancer `docker`.
3. La pile doit tourner avec une image `themes` à jour : le job appelle `docker exec why-themes-1`, et l'évaluation lit
   le dossier `eval/` monté depuis le dossier de déploiement (le tenir à jour avec `main`).

**Sécurité :** si le dépôt est public, un runner auto-hébergé expose la machine à du code venu de PR externes. Exiger une
approbation pour tous les contributeurs externes (*Settings* → *Actions* → *General*), ou ne démarrer le runner que le
temps d'une promotion. Sans runner, le job **appliquer** reste en attente.

## Noms utilisés dans MLflow

| Quoi | Nom |
|---|---|
| Modèle enregistré | `why_themes` |
| Expériences | `why_themes_runs` (pipeline), `why_themes_evaluation` (évaluation) |
| Alias | `champion`, `precedent`, `candidat` |
| Tags d'une version | `verdict`, `pg_run_id`, `evaluation`, `evaluation_run_id`, `promue_le`, `par_qui`, `promotion_<horodatage>` |
| Tags d'un run du pipeline | `pg_run_id`, `verdict`, `raison`, `drift_verdict`, `candidat`, `publie`, `version_modele` |
| Tags d'un run d'évaluation | `verdict`, `nb_relus`, `relecteurs`, `version_modele` |
| Artefacts | modèle journalisé `modele`, `evaluation.yaml`, `controle.json`, `echantillon_relu.json`, `rapport.json`, `fiche-modele.md` |

## Évaluation avec seuils

Seuils dans [config/evaluation.yaml](../config/evaluation.yaml). Ils sont **provisoires**.

| Critère | Seuil | Mesuré |
|---|---|---|
| `precision_paires` : deux articles groupés parlent du même événement | ≥ 0,85 | hors ligne |
| `rappel_paires` : deux articles du même événement sont groupés | ≥ 0,60 | hors ligne |
| `stabilite` : ARI avec le résultat obtenu sans 10 % des articles | ≥ 0,70 | hors ligne |
| `part_bruit` | 0,35 à 0,60 | hors ligne et à chaque run |
| `part_theme_max` : plus gros thème / nombre d'articles | ≤ 0,10 | hors ligne et à chaque run |

La précision et le rappel sont calculés par `mlflow.models.evaluate()`, les seuils appliqués par
`mlflow.validate_evaluation_results()` avec des `MetricThreshold`.

L'évaluation porte sur une fenêtre figée (`eval/fenetre.parquet`) et un échantillon **relu à la main**
(`eval/echantillon.csv`), tous deux versionnés.

```bash
docker compose exec themes python -m src.evaluation preparer --entree /data/gold/<run_id>/entree.parquet
docker compose exec themes python -m src.evaluation evaluer   # code 0 réussi, 1 échec, 2 incomplet
```

`preparer` refuse d'écraser un échantillon existant (`--forcer`).

**Relire.** Dans le CSV (séparateur `;`), remplir pour au moins 200 lignes :

- `evenement` : le verdict, un libellé libre identique pour les articles du même événement ; `isole` si l'article n'a
  aucun pareil ;
- `relecteur` : son nom ; `relu_le` : la date.

`theme_propose` n'est qu'une aide : juger sur le titre et l'extrait. Une ligne sans `evenement` ou sans `relecteur` ne
compte pas, et sous 200 lignes relues le verdict reste `incomplet`. L'échantillon prend des thèmes entiers, leurs plus
proches voisins et du bruit : les scores par paires valent pour cet échantillon, pas pour toute la presse. Chaque run
d'évaluation garde la table relue (titre, extrait, prédiction, verdict, relecteur) dans `echantillon_relu.json`.

**CI.** [test_echantillon.py](../services/themes/tests/test_echantillon.py) évalue les paramètres de `clustering.yaml`
sur l'échantillon versionné, relit les métriques du run et échoue si un seuil est franchi. La CI utilise un MLflow
jetable. Un critère non mesuré apparaît « ignoré » : la CI reste verte tant que l'échantillon n'est pas relu.

## Contrôle de chaque run et dérive

Chaque run réussi porte un verdict (`runs.verdict` et tag MLflow). Le premier qui s'applique :

| Verdict | Quand | Effet |
|---|---|---|
| `recale` | `part_bruit` ou `part_theme_max` hors bornes | thèmes **non publiés**, ligne `themes_recale` au journal |
| `revue` | dérive installée (règle ci-dessous) | publiés, ligne `themes_revue` au journal |
| `indetermine` | moins de 400 articles, ou règles illisibles | publiés |
| `valide` | le reste | publiés |

Un run `recale` reste au statut `succes` (le calcul a abouti) : le job Cronicle n'est pas rouge.

**Dérive.** MLflow ne la calcule pas : [controle.py](../services/themes/src/controle.py) le fait, en lisant la règle
(section `derive`). La presse change de sujets tous les jours, un écart isolé ne dit rien :

1. chaque run est comparé à la référence enregistrée avec le champion ;
2. par jour civil (heure de Paris), on prend la médiane de chaque indicateur ; il faut au moins 4 runs ;
3. **revue** si un même indicateur dépasse son maximum **2 jours de suite**, jour du run compris.

| Indicateur | Mesure | Maximum |
|---|---|---|
| `psi_similarite` | PSI de la ressemblance des articles au centre de la référence | 0,25 |
| `psi_sources` | PSI de la part de chaque source | 0,25 |
| `psi_longueur` | PSI de la longueur des textes | 0,25 |
| `ecart_part_bruit` | écart absolu de la part de bruit | 0,10 |
| `ecart_coherence` | écart absolu de la cohérence moyenne des titres | 0,10 |

Dans MLflow : métriques `drift_psi` (le plus grand des trois PSI) et `drift_<indicateur>`, tag `drift_verdict`
(`ALERTE` quand la règle se déclenche, `OK` sinon, `NON_JUGE` si le run n'est pas comparé).

À surveiller : en début de journée, aucun verdict `revue` tant que le jour n'a pas 4 runs comparés ; la référence vient
d'un seul run ; deux jours de week-end au profil différent pourraient déclencher une revue.

**Que faire d'une revue ?** Lire `controle.json` (médianes par jour), relire des thèmes, refaire une évaluation sur une
fenêtre récente. Si le regroupement s'est dégradé : régler les paramètres, candidate, promotion (c'est le
« ré-entraînement » ici). S'il va bien mais que l'actualité a changé durablement : proposer une version avec les mêmes
paramètres pour renouveler la référence. Rien n'est automatique.

```sql
SELECT run_id, version_registre, verdict, publie, controle->>'raison' AS raison
FROM runs WHERE statut = 'succes' ORDER BY lance_le DESC LIMIT 10;
```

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
