# Dictionnaire de données — collecte (couche brute)

Périmètre borné : **titres, extraits, liens, dates, rubriques**. Pas de texte intégral, pas d'images, pas de commentaires.
Les données sont stockées **telles que reçues** : aucun nettoyage ici (c'est le rôle des couches suivantes).

## Items bruts — `articles_bruts/<source>/<id>.json`

Un fichier JSON par item. Écriture atomique (fichier temporaire puis renommage) : jamais de JSON tronqué.

| Champ | Type | Origine RSS 2.0 | Origine Atom | Exemple / remarques |
|---|---|---|---|---|
| `id` | texte (sha1 hex) | calculé | calculé | `sha1(source + "\n" + lien)`. Donne aussi le nom du fichier : **c'est la garantie d'idempotence** |
| `source` | texte | — | — | identifiant de la source (`lemonde`), clé de `sources.id` |
| `lien` | texte (URL) | `link` | `link[@rel=alternate]` | normalisé : schéma/hôte en minuscules, sans `#fragment`, sans `utm_*`, sans `/` final. Repli sur `guid` / `id` si absent |
| `titre` | texte, nullable | `title` | `title` | tel que reçu (espaces insécables ` ` conservés) |
| `resume` | texte, nullable | `description` | `summary` | tel que reçu, balises HTML éventuelles comprises ; tronqué à 2 000 caractères. Absent chez Le Parisien |
| `publie_le` | ISO 8601 UTC, nullable | `pubDate` | `published`, sinon `updated` | converti en UTC par feedparser. `null` si le flux ne donne pas de date (Le Parisien) |
| `recupere_le` | ISO 8601 UTC | — | — | instant de la collecte. Un item n'est écrit qu'une fois : c'est la **première** collecte |
| `rubrique` | liste de textes, nullable | `category` (répétable) | `category[@term]` | `["Politique"]`. `null` si le flux n'en donne pas (Le Monde, Libération, Franceinfo…) |
| `payload` | objet | tout l'`<item>` | tout l'`<entry>` | entrée feedparser **sans** : `content` (texte intégral), `enclosures`/`media_*` (images), `comments`, champs `*_parsed` dérivés. Garde les champs propres à chaque éditeur (`credit`, `surtitre`, `author`, `post-id`…) |

Rejeu : le `payload` suffit à reconstruire un champ qu'on aurait mal extrait, sans retélécharger.

## Table `sources` (Postgres) — migrations `services/ingest/migrations/`

| Colonne | Type | Rôle |
|---|---|---|
| `id` | texte, PK | identifiant stable, repris de `config/sources.yml` |
| `nom` | texte | nom affiché |
| `type` | `rss` \| `atom` | détecté à la première réussite |
| `url_flux` | texte, unique | |
| `actif` | booléen | `false` = **en sommeil** (ou coupée à la main) : ignorée par la collecte |
| `derniere_reussite` | timestamptz | dernier 200 **ou 304** |
| `echecs_consecutifs` | entier | +1 par run échoué, remis à 0 au premier succès. À **3** : `actif = false` |
| `etag` | texte | renvoyé en `If-None-Match` |
| `last_modified` | texte | renvoyé tel quel en `If-Modified-Since` |
| `derniere_erreur` | texte *(migration 002)* | `HTTP 503`, `flux illisible…` |
| `en_sommeil_depuis` | timestamptz *(migration 002)* | |

`schema_migrations(version, applique_le)` trace les migrations appliquées (`001`, `002`…). Une migration appliquée ne se modifie
jamais : on en ajoute une nouvelle.

## Journaux — `logs/collecte.jsonl` (et sortie standard)

Une ligne JSON par événement. Par source : `{ts, evt:"source", source, statut (ok|inchange|echec), http, recus, ecrits, ignores, tentatives, duree_ms, erreur, echecs_consecutifs}`.
Par run : `{evt:"run", sources, ok, inchange, echecs, endormies_ce_run, deja_endormies, recus, ecrits, ignores, duree_ms}`.
Alerte : `{evt:"source_en_sommeil", niveau:"WARNING", source, erreur, action}`.

`recus = ecrits + ignores` : « ignorés » = déjà présents (clé `(source, lien)`).

## Questions de la séance suivante

```bash
docker compose exec ingest python -m src.cli stats    # nombre d'articles par source
docker compose exec ingest python -m src.cli status   # état par source ; code 2 si au moins une dort
```
