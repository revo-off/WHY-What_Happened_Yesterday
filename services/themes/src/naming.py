"""Nommage par mots discriminants (c-TF-IDF) : fréquents dans le thème, rares dans les autres."""
import numpy as np
from sklearn.feature_extraction.text import CountVectorizer

MOTS_VIDES = set("""
ai aie ainsi alors après as assez au aucun aujourd auprès aura aurait aussi autre autres aux avaient avait avant avec avez
avoir avons ayant bien bon car ce ceci cela celle celles celui cent cependant certains ces cet cette ceux chaque chez cinq
comme comment contre dans de dedans dehors depuis dernier dernière derniers des dès deux devant doit doivent donc dont du
durant elle elles en encore enfin entre envers est et étaient était étant été être eu eux fait faire fais faisant fois font
hier hors hui il ils je jour jours jusqu jusque la là le lequel les lesquels leur leurs lors lorsque lui ma mais malgré me
même mêmes mes mettre mien mieux moi moins mois mon monde ne ni nom non nos notamment notre nous nouveau nouveaux nouvelle
nouvelles on ont ou où par parce parmi pas pendant personne personnes peu peut peuvent plus plusieurs plutôt pour pourquoi
pourrait près puis puisque qu quand quant quatre que quel quelle quelles quelques quels qui quoi sa sans sauf se sein selon
sera serait ses si sien soir soit son sont sous suis suite sur ta tandis tant te tel telle tels tes toi ton toujours tous
tout toute toutes trois trop très tu un une va vers veut via voici voilà voir vont vos votre vous vu ça an ans matin semaine
année annonce annoncé lundi mardi mercredi jeudi vendredi samedi dimanche janvier février mars avril mai juin juillet août
septembre octobre novembre décembre photo vidéo article lire direct déjà face
""".split())

# mots de 2 lettres ou plus, sans chiffres ; les mots composés (« porte-parole ») restent entiers
VECTORISEUR = dict(lowercase=True, token_pattern=r"(?u)\b[^\W\d_][^\W\d_]+(?:-[^\W\d_]+)*\b", stop_words=sorted(MOTS_VIDES))


def nommer(textes, labels, nb_mots_cles=8, nb_mots_nom=3):
    """{label: {"nom", "mots_cles"}} pour chaque thème (le bruit n'est pas nommé)."""
    labels = np.asarray(labels)
    classes = sorted({int(c) for c in labels if c >= 0})
    if not classes:
        return {}
    vec = CountVectorizer(**VECTORISEUR)
    comptes = vec.fit_transform(textes)  # documents x mots ; le bruit compte dans le vocabulaire de référence
    mots = vec.get_feature_names_out()
    par_classe = np.vstack([np.asarray(comptes[labels == c].sum(axis=0)).ravel() for c in classes])
    docs_par_classe = np.vstack([np.asarray((comptes[labels == c] > 0).sum(axis=0)).ravel() for c in classes])
    total = np.asarray(comptes.sum(axis=0)).ravel()
    tf = par_classe / np.maximum(par_classe.sum(axis=1, keepdims=True), 1)
    idf = np.log1p(comptes.sum() / len(classes) / np.maximum(total, 1))
    # un mot-clé doit apparaître dans au moins 2 articles du thème : sinon il décrit un article, pas le thème
    scores = tf * idf * (docs_par_classe >= 2)
    out = {}
    for ligne, c in enumerate(classes):
        ordre = np.argsort(-scores[ligne], kind="stable")[:nb_mots_cles]
        cles = [str(mots[k]) for k in ordre if scores[ligne, k] > 0]
        out[c] = {"nom": " · ".join(cles[:nb_mots_nom]) or f"theme {c}", "mots_cles": cles}
    return out
