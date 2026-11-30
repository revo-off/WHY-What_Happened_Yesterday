-- Pour que « quelqu'un voie » pourquoi et depuis quand une source dort.
ALTER TABLE sources
    ADD COLUMN derniere_erreur   TEXT,
    ADD COLUMN en_sommeil_depuis TIMESTAMPTZ;
