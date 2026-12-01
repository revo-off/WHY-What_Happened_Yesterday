# Les pièges des flux — démonstration sur deux sources

Constats faits sur les flux réels le 2026-11-30 (premier passage : 551 items, 15 sources).

## Mediapart (RSS 2.0 riche) vs Le Parisien (RSS 2.0 minimal)

| | Mediapart | Le Parisien |
|---|---|---|
| Champs par `<item>` | `title`, `link`, `description`, `pubDate`, `guid`, `dc:creator`, `category`… | **`title` et `link` seulement** |
| Date | `pubDate` | **aucune** (100 % des items) |
| Résumé | `description` dans un `CDATA` | **aucun** |
| Rubrique | `category` multiples (rubrique + mots-clés mélangés dans la liste) | aucune |
| Où est l'information ? | partout | la rubrique et la date se devinent **dans l'URL** (`…-30-11-2026-6VAAET….php`) |

**Conséquences retenues**

1. On ne peut pas supposer qu'un item a une date : `publie_le` est nullable. La date de première vue (`recupere_le`) est alors la seule
   référence temporelle, d'où l'importance de la conserver et de ne jamais réécrire un item.
2. Le `guid` n'est pas fiable partout (absent chez Le Parisien) : la clé est **`(source, lien)`**.
3. Un parseur éprouvé (**feedparser**) absorbe les différences de vocabulaire (`pubDate`/`updated`/`published`,
   `description`/`summary`, `guid`/`id`, RSS vs Atom) et les dates en RFC 822/ISO. Écrire le nôtre n'aurait rien apporté.
4. `payload` conserve ce qui est propre à chaque éditeur (`credit`, `surtitre`, `post-id`, `href`…) sans le promouvoir en colonne.

## Autres pièges rencontrés

- **Un `User-Agent` trop « bavard » est bloqué.** `…(compatible; WHY-bot/0.2; +https://github.com/…)` donne **403** chez lunion.fr
  (pare-feu), alors que `…(compatible; WHY-bot/0.2)` passe en 200. On reste identifiable (le nom du bot) sans le `+url`.
- **Un 200 n'est pas un flux.** Une page HTML d'erreur ou de login en 200 donne zéro item sans erreur du parseur ; on teste
  `feed.version` (ni RSS ni Atom → erreur permanente), sinon une source cassée passerait pour « calme ».
- **`ETag` / `Last-Modified` ne sont pas servis partout** : Franceinfo, Le JDD et Les NC répondent 304 au second passage, les autres
  renvoient tout à chaque fois. L'idempotence sur `(source, lien)` est donc indispensable, les en-têtes ne sont qu'une économie.
- **Espaces insécables** (` `) dans les titres français (« Ebola :  »). Conservés tels quels ici ; à traiter en couche suivante.
- **Un même éditeur, plusieurs flux** (3 flux `lunion.fr`) : collectés séquentiellement avec 1 s d'écart minimum.
- **Volumes très différents** (Mediapart 10 items, La Dépêche et Le Parisien 100) : un flux n'est qu'une fenêtre glissante. Un flux de
  10 items n'est sans perte à 30 min d'intervalle que si l'éditeur publie moins de 10 items par demi-heure : à surveiller sur
  les sources les plus actives.
