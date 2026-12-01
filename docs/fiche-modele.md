# Fiche modèle : `why_themes`, version 1

Regroupement en thèmes des articles de presse française des dernières 24 h. État au 01/12/2026.

## Identité

| | |
|---|---|
| Version, alias | 1, `champion` |
| Mise en service | 01/12/2026 15:49:03 UTC, amorçage automatique, **sans évaluation préalable** |
| Run créateur | `20261201T154847Z-0cbc0e` (MLflow `63c870b42dad455ebb15e304bbc7411e`) |
| Entrée du run | 768 articles, 24 h jusqu'au 01/12 15:48 UTC, empreinte `b06e88f4eb69` |
| Code | empreinte `ea715e89025e` ; `scikit-learn` 1.9.1, `numpy` 2.5.1, `mlflow` 3.18.0 |
| Version précédente | aucune |

## Usage

- **Prévu :** repérer les sujets du jour dans les flux RSS collectés, avec un titre et les articles de chaque thème.
- **Hors usage :** mesurer l'importance réelle d'un sujet, comparer ou juger les médias, décider quoi que ce soit au
  sujet d'une personne. Un article sans thème n'est pas un article sans intérêt.

## Composition

| Élément | Valeur |
|---|---|
| Embeddings | `paraphrase-multilingual-MiniLM-L12-v2`, 384 dimensions, CPU |
| Poids | révision `faf4aa422582`, `fastembed` 0.9.1 |
| Regroupement | HDBSCAN, `min_cluster_size=3`, `min_samples=2`, sélection `leaf` |
| Entrée | titre + extrait |
| Titres | groupes de mots tirés des articles, sans modèle de langage |
| Apprentissage | aucun poids appris par le projet |

## Données

Flux RSS de 15 sources françaises ([sources.yml](../config/sources.yml)) : titres, extraits, liens, dates, sans texte
intégral, filtrés par le contrôle qualité (réussi avant ce run). Le run créateur compte 14 sources ; les plus
présentes : Le Parisien 19 %, La Dépêche 15 %, Ouest-France 11 %, Libération 10 %, Le Monde 9 %.

## Performances

**Run créateur :** 75 thèmes, plus gros 31 articles (4 %), bruit 46,35 %, silhouette 0,398 (bruit exclu), cohérence des
titres 0,805, verdict `valide`.

**Évaluation hors ligne**, mêmes paramètres, fenêtre figée de 765 articles (`eval/`), mesurée le 01/12/2026 sur un
MLflow temporaire : elle n'est pas rattachée à la version 1 dans le registre.

| Critère | Seuil | Résultat |
|---|---|---|
| Précision par paires | ≥ 0,85 | **non mesurée** |
| Rappel par paires | ≥ 0,60 | **non mesuré** |
| Stabilité sans 10 % des articles (ARI) | ≥ 0,70 | 0,846 |
| Part de bruit | 0,35 à 0,60 | 0,515 |
| Plus gros thème | ≤ 0,10 | 0,017 |

**Verdict : incomplet.** 0 article relu sur les 200 demandés : rien ne prouve encore que les thèmes sont justes. Les
seuils sont provisoires.

## Limites et risques

- Texte tronqué à 128 tokens : la fin des extraits longs ne compte pas.
- Près d'un article sur deux reste sans thème.
- Un même événement peut être coupé en plusieurs thèmes ; un thème peut mêler des sujets (marqué « mixte »).
- Titres automatiques parfois peu parlants.
- Le Parisien, source la plus présente, ne donne ni heure ni extrait : articles datés à minuit UTC.
- Choix de HDBSCAN contre KMeans et BERTopic fondé sur un essai d'une journée.
- La couverture reflète les flux collectés, pas l'ensemble de l'actualité.

## Supervision et cycle de vie

- **Chaque run :** verdict `valide`, `revue`, `recale` ou `indetermine` ; un run recalé n'est pas publié.
- **Revue :** un même indicateur de dérive au-dessus de son maximum 2 jours de suite. Seuils non calibrés ; référence
  tirée du seul run créateur.
- **Changement de version :** candidate, évaluation, promotion. La CI exige une évaluation réussie ; la voie manuelle
  accepte une évaluation absente ou incomplète.
- **Retour arrière :** alias `precedent`. Testé automatiquement, pas encore exécuté sur le registre réel.
- **Détails :** [mlops.md](mlops.md), [evaluation.yaml](../config/evaluation.yaml).

## Responsable

- Responsable du modèle : **à compléter**.
- Prochaine revue : **à compléter** (proposition : après 7 jours de runs et la relecture de l'échantillon).
