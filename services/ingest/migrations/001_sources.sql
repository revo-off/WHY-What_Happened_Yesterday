-- Registre des sources de collecte et état de santé de chacune.
CREATE TABLE sources (
    id                  TEXT PRIMARY KEY,           -- identifiant stable (ex. lemonde), repris de config/sources.yml
    nom                 TEXT        NOT NULL,
    type                TEXT        NOT NULL DEFAULT 'rss' CHECK (type IN ('rss', 'atom')),
    url_flux            TEXT        NOT NULL UNIQUE,
    actif               BOOLEAN     NOT NULL DEFAULT TRUE,   -- FALSE = en sommeil (ou désactivée à la main)
    derniere_reussite   TIMESTAMPTZ,                         -- dernier 200 ou 304
    echecs_consecutifs  INTEGER     NOT NULL DEFAULT 0 CHECK (echecs_consecutifs >= 0),
    etag                TEXT,                                -- pour If-None-Match
    last_modified       TEXT                                 -- pour If-Modified-Since (tel que reçu)
);
