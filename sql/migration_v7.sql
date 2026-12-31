-- Version 7 : statuts du cahier des charges (§8.5), deux nouvelles règles et analyse
-- incrémentale. Appliqué par ouvrir_base après migration_v6.sql ; aucune donnée n'est perdue.
-- SQLite ne sait pas modifier une contrainte CHECK : alertes et historique_alertes sont
-- recopiées dans des tables neuves. Les clés étrangères sont suspendues le temps de la copie.
PRAGMA foreign_keys = OFF;
BEGIN IMMEDIATE;

-- Statuts : NOUVELLE → EN_COURS (prise en charge) → CONFIRMEE ou REJETEE (décision
-- définitive) → CLOTUREE. decision garde la décision une fois l'alerte clôturée.
CREATE TABLE alertes_v7 (
    id              INTEGER PRIMARY KEY,
    type            TEXT    NOT NULL CHECK (type IN ('compte_vide', 'fractionnement',
                        'compte_mule', 'montant_inhabituel', 'circuit', 'hausse_activite',
                        'nouveaux_partenaires', 'modele')),
    compte          TEXT    NOT NULL REFERENCES comptes (numero),
    step            INTEGER NOT NULL,
    score           INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
    explication     TEXT    NOT NULL,
    statut          TEXT    NOT NULL DEFAULT 'NOUVELLE'
                        CHECK (statut IN ('NOUVELLE', 'EN_COURS', 'CONFIRMEE', 'REJETEE',
                                          'CLOTUREE')),
    date_creation   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    traitee_par     INTEGER REFERENCES utilisateurs (id),
    date_traitement TEXT,
    commentaire     TEXT,
    probabilite     REAL    CHECK (probabilite BETWEEN 0 AND 1),
    modele_id       INTEGER REFERENCES modeles (id),
    bareme_id       INTEGER REFERENCES baremes (id),
    decision        TEXT    CHECK (decision IN ('CONFIRMEE', 'REJETEE')),
    -- Ouverte : ni décision, ni auteur, ni date. Décidée ou clôturée : les trois.
    CHECK ((statut IN ('NOUVELLE', 'EN_COURS') AND decision IS NULL AND traitee_par IS NULL
            AND date_traitement IS NULL)
        OR (statut IN ('CONFIRMEE', 'REJETEE', 'CLOTUREE') AND decision IS NOT NULL
            AND traitee_par IS NOT NULL AND date_traitement IS NOT NULL)),
    CHECK (statut NOT IN ('CONFIRMEE', 'REJETEE') OR decision = statut)
);
INSERT INTO alertes_v7 (id, type, compte, step, score, explication, statut, date_creation,
                        traitee_par, date_traitement, commentaire, probabilite, modele_id,
                        bareme_id, decision)
    SELECT id, type, compte, step, score, explication, statut, date_creation, traitee_par,
           date_traitement, commentaire, probabilite, modele_id, bareme_id,
           CASE WHEN statut IN ('CONFIRMEE', 'REJETEE') THEN statut END
    FROM alertes;
DROP TABLE alertes;
ALTER TABLE alertes_v7 RENAME TO alertes;
CREATE INDEX idx_alertes_priorite ON alertes (statut, score DESC, step, id);
CREATE INDEX idx_alertes_compte ON alertes (compte);

-- Nouveaux événements : prise en charge, clôture et simple observation.
CREATE TABLE historique_v7 (
    id             INTEGER PRIMARY KEY,
    alerte_id      INTEGER NOT NULL REFERENCES alertes (id),
    date           TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    evenement      TEXT    NOT NULL
                       CHECK (evenement IN ('CREATION', 'MISE_A_JOUR', 'EN_COURS', 'COMMENTAIRE',
                                            'CONFIRMEE', 'REJETEE', 'CLOTUREE')),
    score          INTEGER NOT NULL,
    utilisateur_id INTEGER REFERENCES utilisateurs (id),
    commentaire    TEXT,
    probabilite    REAL,
    bareme_id      INTEGER REFERENCES baremes (id)
);
INSERT INTO historique_v7 SELECT id, alerte_id, date, evenement, score, utilisateur_id,
                                 commentaire, probabilite, bareme_id FROM historique_alertes;
DROP TABLE historique_alertes;
ALTER TABLE historique_v7 RENAME TO historique_alertes;
CREATE INDEX idx_historique_alerte ON historique_alertes (alerte_id);

-- Nouvelle version du barème : celle qui était active, plus le poids des deux règles.
INSERT INTO baremes (auteur_id, poids, seuil_eleve, seuil_moyen, motif, actif)
    SELECT NULL, json_set(poids, '$.hausse_activite', 0.6, '$.nouveaux_partenaires', 0.5),
           seuil_eleve, seuil_moyen,
           'Ajout des règles « hausse d''activité » et « nouveaux partenaires » (cahier des '
           || 'charges, §7.4 A et E) ; les autres valeurs sont reprises du barème précédent', 0
    FROM baremes WHERE actif = 1;
-- En deux temps : un seul barème peut être actif, même pendant la mise à jour.
UPDATE baremes SET actif = 0 WHERE actif = 1;
UPDATE baremes SET actif = 1 WHERE id = (SELECT MAX(id) FROM baremes);

-- Analyse incrémentale : dernière transaction déjà analysée. 0 : tout reste à analyser.
CREATE TABLE etat_analyse (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    derniere_transaction INTEGER NOT NULL DEFAULT 0
);
INSERT INTO etat_analyse (id) VALUES (1);

PRAGMA user_version = 7;
COMMIT;
PRAGMA foreign_keys = ON;
