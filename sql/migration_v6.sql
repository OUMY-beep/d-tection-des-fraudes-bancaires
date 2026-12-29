-- Version 6 : barème du score versionné, et trace de ce qui a produit chaque score.
-- Appliqué par ouvrir_base après migration_v5.sql ; les scores existants ne changent pas.
BEGIN IMMEDIATE;

-- Une ligne par version : poids des règles et seuils des niveaux. Jamais modifiée ensuite ;
-- un changement crée une nouvelle version, qui devient la seule active.
CREATE TABLE baremes (
    id            INTEGER PRIMARY KEY,
    date_creation TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,  -- UTC
    auteur_id     INTEGER REFERENCES utilisateurs (id),        -- NULL : valeurs initiales
    poids         TEXT    NOT NULL CHECK (json_valid(poids)),  -- {"règle": poids entre 0 et 1}
    seuil_eleve   INTEGER NOT NULL,
    seuil_moyen   INTEGER NOT NULL,
    motif         TEXT    NOT NULL,                            -- pourquoi ce changement
    actif         INTEGER NOT NULL DEFAULT 0 CHECK (actif IN (0, 1)),
    CHECK (0 < seuil_moyen AND seuil_moyen < seuil_eleve AND seuil_eleve <= 100)
);
CREATE UNIQUE INDEX idx_bareme_actif ON baremes (actif) WHERE actif = 1;

-- Valeurs utilisées jusqu'ici (POIDS_INITIAUX et SEUILS_INITIAUX dans bareme.py).
INSERT INTO baremes (id, poids, seuil_eleve, seuil_moyen, motif, actif) VALUES (1,
    '{"compte_vide": 0.8, "compte_mule": 0.8, "circuit": 0.7, "fractionnement": 0.6, "montant_inhabituel": 0.5}',
    80, 60, 'Valeurs initiales du projet : poids choisis selon la gravité du comportement, ' ||
            'sans validation par des experts métier (rapport, tableau des poids)', 1);

-- Score métier et probabilité brute du modèle restent séparés : l'alerte garde la
-- probabilité, le modèle et le barème qui ont donné son score.
ALTER TABLE alertes ADD COLUMN probabilite REAL CHECK (probabilite BETWEEN 0 AND 1);
ALTER TABLE alertes ADD COLUMN modele_id INTEGER REFERENCES modeles (id);
ALTER TABLE alertes ADD COLUMN bareme_id INTEGER REFERENCES baremes (id);
ALTER TABLE historique_alertes ADD COLUMN probabilite REAL;
ALTER TABLE historique_alertes ADD COLUMN bareme_id INTEGER REFERENCES baremes (id);

-- Alertes existantes : toutes calculées avec le barème 1. Leur probabilité n'est
-- reconstituée que si la base n'a connu qu'un modèle ; sinon on ne sait pas lequel a servi.
UPDATE alertes SET bareme_id = 1;
UPDATE historique_alertes SET bareme_id = 1;
UPDATE alertes SET
    probabilite = (SELECT MAX(p.probabilite) FROM alerte_transactions AS l
                   JOIN predictions AS p ON p.transaction_id = l.transaction_id
                   WHERE l.alerte_id = alertes.id),
    modele_id = (SELECT MAX(p.modele_id) FROM alerte_transactions AS l
                 JOIN predictions AS p ON p.transaction_id = l.transaction_id
                 WHERE l.alerte_id = alertes.id)
WHERE (SELECT COUNT(*) FROM modeles) = 1;

PRAGMA user_version = 6;
COMMIT;
