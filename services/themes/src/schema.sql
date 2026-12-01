-- Schéma du service themes, rejouable sans effet (IF NOT EXISTS / OR REPLACE).
CREATE TABLE IF NOT EXISTS runs (
    run_id         TEXT PRIMARY KEY,
    lance_le       TIMESTAMPTZ NOT NULL DEFAULT now(),
    termine_le     TIMESTAMPTZ,
    statut         TEXT NOT NULL DEFAULT 'en_cours' CHECK (statut IN ('en_cours', 'succes', 'echec')),
    erreur         TEXT,
    fenetre_debut  TIMESTAMPTZ,
    fenetre_fin    TIMESTAMPTZ NOT NULL,
    nb_articles    INTEGER,
    hash_entree    TEXT,
    modele         TEXT,
    modele_version TEXT,
    parametres     JSONB,    -- config/clustering.yaml au moment du run
    versions       JSONB,    -- bibliothèques et empreinte du code
    qualite        JSONB,    -- résultat du contrôle qualité qui précède
    metriques      JSONB,
    artefacts      JSONB     -- chemin et SHA-256 des fichiers produits
);

-- Version du modèle (MLflow) et contrôle de chaque run, ajoutés après coup : rejouable sur une base existante.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS version_registre TEXT;      -- version du Model Registry utilisée
ALTER TABLE runs ADD COLUMN IF NOT EXISTS candidat BOOLEAN NOT NULL DEFAULT FALSE;  -- essai d'une nouvelle version
ALTER TABLE runs ADD COLUMN IF NOT EXISTS verdict  TEXT;              -- 'valide' | 'revue' | 'recale' | 'indetermine'
ALTER TABLE runs ADD COLUMN IF NOT EXISTS controle JSONB;             -- raison, seuils, dérive jour par jour
ALTER TABLE runs ADD COLUMN IF NOT EXISTS publie   BOOLEAN NOT NULL DEFAULT TRUE;   -- visible dans themes_courants
ALTER TABLE runs ADD COLUMN IF NOT EXISTS mlflow_run_id TEXT;

CREATE TABLE IF NOT EXISTS embeddings (
    article_id  TEXT NOT NULL,
    modele      TEXT NOT NULL,      -- nom + révision des poids + version de fastembed
    texte_hash  TEXT NOT NULL,
    vecteur     REAL[] NOT NULL,
    cree_le     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (article_id, modele, texte_hash)
);

CREATE TABLE IF NOT EXISTS themes (
    id        BIGSERIAL PRIMARY KEY,
    run_id    TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    nom       TEXT NOT NULL,
    mots_cles TEXT[] NOT NULL,
    taille    INTEGER NOT NULL
);

-- Titre et description (services/themes/src/titres.py) ajoutés après coup : rejouable sur une base existante.
ALTER TABLE themes ADD COLUMN IF NOT EXISTS titre         TEXT;
ALTER TABLE themes ADD COLUMN IF NOT EXISTS description   TEXT;
ALTER TABLE themes ADD COLUMN IF NOT EXISTS titre_methode TEXT;     -- 'groupe' (groupes de mots) | 'repli' (titre d'article)
ALTER TABLE themes ADD COLUMN IF NOT EXISTS coherence     REAL;     -- part des articles qui contiennent un groupe du titre
ALTER TABLE themes ADD COLUMN IF NOT EXISTS mixte         BOOLEAN NOT NULL DEFAULT FALSE;  -- cohérence sous le seuil

-- Les articles en bruit n'ont pas de ligne ici (ils sont dans l'artefact affectations.parquet).
CREATE TABLE IF NOT EXISTS articles_themes (
    run_id     TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    article_id TEXT NOT NULL,
    theme_id   BIGINT NOT NULL REFERENCES themes ON DELETE CASCADE,
    source     TEXT NOT NULL,
    titre      TEXT NOT NULL,
    lien       TEXT,
    publie_le  TIMESTAMPTZ,
    PRIMARY KEY (run_id, article_id)
);

-- « Les thèmes du jour » : ceux du run réussi et publié dont la fenêtre est la plus récente (ni recalé, ni candidat).
CREATE OR REPLACE VIEW themes_courants AS
SELECT t.run_id, r.fenetre_fin, t.id AS theme_id, t.nom, t.mots_cles, t.taille,
       t.titre, t.description, t.mixte, t.coherence, t.titre_methode
FROM themes t JOIN runs r USING (run_id)
WHERE t.run_id = (SELECT run_id FROM runs WHERE statut = 'succes' AND publie
                  ORDER BY fenetre_fin DESC, lance_le DESC LIMIT 1);
