# Qualité des données brutes — items qui n'ont rien à faire dans une gazette

> **Premier relevé, à compléter.** Établi sur le premier passage (2026-11-30, 551 items, 15 sources) par recherche de motifs
> (horoscope, programme TV, jeux, publi-reportage, carnet, météo, direct, titres courts…) puis lecture à la main.
> À la reprise : relancer sur toute la collecte, confirmer ou écarter, et chercher ce que les motifs ne voient pas.
> **Non trouvés dans ce premier passage** : titre vide, titre de moins de 12 caractères, horoscope, publi-reportage, mots fléchés.
> Le relevé est donc volontairement partiel sur ces catégories : ce n'est pas la preuve qu'elles n'existent pas.

## Dix items repérés

| # | Source | Titre (début) | Pourquoi ça n'a pas sa place | Catégorie |
|---|---|---|---|---|
| 1 | leparisien | « Audiences TV : Carton pour France-Afrique du Sud sur TF 1, le gagnant entre « Oppenheimer » et… » | audiences/programmes TV, pas de l'actualité | programme TV |
| 2 | humanite | « « L'Esclavage et ses réseaux », « Devenir Margot »… : notre programme télé et podcast de la semaine » | programme télé | programme TV |
| 3 | ladepeche | « La Dépêche du Midi lance son espace jeux : à vos neurones, prêts, jouez ! » | autopromotion du journal | autopromo / jeu |
| 4 | lnc | « Black Friday : trois jours de bonnes affaires dans les magasins à partir de vendredi » | contenu commercial, proche du publi-rédactionnel | commercial |
| 5 | ladepeche | « Ce musicien de jazz toulousain est décédé à 75 ans… » (rubrique *Carnet noir*) | carnet / nécrologie, rubrique à part | carnet |
| 6 | union-marne | « Météo : la vigilance grand froid se poursuit… » | bulletin météo, périmé en quelques heures | météo |
| 7 | lemonde | « EN DIRECT, guerre en Ukraine : un quart des drones russes… » | live : texte réécrit en continu, un seul lien pour des dizaines de mises à jour | direct |
| 8 | lefigaro | « EN DIRECT - Présidentielle 2027 : Sébastien Chenu appelle Emmanuel Macron… » | idem | direct |
| 9 | liberation | « EN DIRECT – Majorité absolue pour la droite et l'extrême droite en Espagne… » | idem | direct |
| 10 | ladepeche | « DIRECT. TFC - Rennes : la belle victoire des Violets… » (rubrique *Lives et Débriefs*) | live sportif | direct |

## Problèmes structurels (pas des items isolés)

- **Le Parisien** : 100 % des items sans date ni résumé (cf. [pieges_flux.md](pieges_flux.md)). Inutilisable tel quel pour trier par date.
- **Rubriques absentes** chez Le Monde, Libération, Franceinfo, Ouest-France, Sud Ouest, Le Parisien, Les NC : on ne peut pas filtrer
  « Carnet », « Météo » ou « Jeux » par rubrique chez eux, seulement par titre ou par URL.
- **Un « direct » = un lien, plusieurs contenus** : l'idempotence sur `(source, lien)` garde la première version et ignore les mises à jour.

## Faux positifs écartés (à ne pas filtrer)

Un motif « jeu » seul attrape à tort « …dans l'histoire du **jeu** vidéo » (Le Figaro, rubrique *Jeux vidéo*, légitime). Filtrer par
**rubrique + mot entier**, jamais par sous-chaîne.
