-- Schéma de la base : détection de fraude (PaySim)
-- SGBD : SQLite. Les clés étrangères sont à activer à chaque connexion.
PRAGMA foreign_keys = ON;

CREATE TABLE utilisateurs (
    id                INTEGER PRIMARY KEY,
    nom               TEXT    NOT NULL,
    email             TEXT    NOT NULL UNIQUE,
    mot_de_passe_hash TEXT    NOT NULL,
    role              TEXT    NOT NULL CHECK (role IN ('ANALYSTE', 'ADMIN')),
    actif             INTEGER NOT NULL DEFAULT 1 CHECK (actif IN (0, 1))
);

-- Dans PaySim, le préfixe du numéro donne le type : C = client, M = marchand.
CREATE TABLE comptes (
    numero TEXT PRIMARY KEY NOT NULL,
    type   TEXT NOT NULL CHECK (type IN ('CLIENT', 'MARCHAND'))
);

-- Un enregistrement par fichier CSV importé ; l'empreinte empêche un double import.
CREATE TABLE imports (
    id              INTEGER PRIMARY KEY,
    nom_fichier     TEXT    NOT NULL,
    empreinte       TEXT    NOT NULL UNIQUE,  -- SHA-256 du contenu
    date_import     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    lignes_valides  INTEGER NOT NULL DEFAULT 0 CHECK (lignes_valides >= 0),
    lignes_rejetees INTEGER NOT NULL DEFAULT 0 CHECK (lignes_rejetees >= 0)
);

-- Les soldes sont des instantanés avant/après chaque transaction (PaySim).
CREATE TABLE transactions (
    id                 INTEGER PRIMARY KEY,
    import_id          INTEGER REFERENCES imports (id),  -- NULL si saisie manuelle
    step               INTEGER NOT NULL CHECK (step >= 1),  -- 1 step = 1 heure
    type               TEXT    NOT NULL CHECK (type IN
                           ('CASH_IN', 'CASH_OUT', 'DEBIT', 'PAYMENT', 'TRANSFER')),
    montant            NUMERIC NOT NULL CHECK (montant >= 0),
    compte_orig        TEXT    NOT NULL REFERENCES comptes (numero),
    ancien_solde_orig  NUMERIC NOT NULL,
    nouveau_solde_orig NUMERIC NOT NULL,
    compte_dest        TEXT    NOT NULL REFERENCES comptes (numero),
    ancien_solde_dest  NUMERIC NOT NULL,
    nouveau_solde_dest NUMERIC NOT NULL,
    fraude_reelle      INTEGER CHECK (fraude_reelle IN (0, 1)),  -- isFraud ; NULL si inconnue
    signalee_par_regle INTEGER NOT NULL DEFAULT 0
                           CHECK (signalee_par_regle IN (0, 1))  -- isFlaggedFraud
);
CREATE INDEX idx_transactions_orig ON transactions (compte_orig);
CREATE INDEX idx_transactions_dest ON transactions (compte_dest);

CREATE TABLE modeles (
    id                INTEGER PRIMARY KEY,
    nom               TEXT    NOT NULL,
    version           TEXT    NOT NULL,
    algorithme        TEXT    NOT NULL,
    seuil             REAL    NOT NULL DEFAULT 0.5 CHECK (seuil BETWEEN 0 AND 1),
    precision_score   REAL,
    rappel            REAL,
    auc_pr            REAL,
    actif             INTEGER NOT NULL DEFAULT 0 CHECK (actif IN (0, 1)),
    date_entrainement TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (nom, version)
);
-- Un seul modèle actif à la fois.
CREATE UNIQUE INDEX idx_modele_actif ON modeles (actif) WHERE actif = 1;

CREATE TABLE predictions (
    id              INTEGER PRIMARY KEY,
    transaction_id  INTEGER NOT NULL REFERENCES transactions (id),
    modele_id       INTEGER NOT NULL REFERENCES modeles (id),
    probabilite     REAL    NOT NULL CHECK (probabilite BETWEEN 0 AND 1),
    fraude_predite  INTEGER NOT NULL CHECK (fraude_predite IN (0, 1)),
    date_prediction TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (transaction_id, modele_id)
);

-- Une alerte porte sur un cas : une ou plusieurs transactions, signalées par une
-- règle (type = nom du détecteur) ou par le modèle seul (type = 'modele').
CREATE TABLE alertes (
    id              INTEGER PRIMARY KEY,
    type            TEXT    NOT NULL CHECK (type IN ('compte_vide', 'fractionnement',
                        'compte_mule', 'montant_inhabituel', 'circuit', 'modele')),
    compte          TEXT    NOT NULL REFERENCES comptes (numero),
    step            INTEGER NOT NULL,             -- dernière opération du cas
    score           INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
    explication     TEXT    NOT NULL,
    statut          TEXT    NOT NULL DEFAULT 'NOUVELLE'
                        CHECK (statut IN ('NOUVELLE', 'CONFIRMEE', 'REJETEE')),
    date_creation   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    traitee_par     INTEGER REFERENCES utilisateurs (id),
    date_traitement TEXT,
    commentaire     TEXT,
    -- Une alerte traitée a toujours un auteur et une date.
    CHECK ((statut = 'NOUVELLE' AND traitee_par IS NULL AND date_traitement IS NULL)
        OR (statut <> 'NOUVELLE' AND traitee_par IS NOT NULL AND date_traitement IS NOT NULL))
);
CREATE INDEX idx_alertes_statut ON alertes (statut, score);
CREATE INDEX idx_alertes_compte ON alertes (compte);

CREATE TABLE alerte_transactions (
    alerte_id      INTEGER NOT NULL REFERENCES alertes (id),
    transaction_id INTEGER NOT NULL REFERENCES transactions (id),
    PRIMARY KEY (alerte_id, transaction_id)
) WITHOUT ROWID;
CREATE INDEX idx_alerte_transactions ON alerte_transactions (transaction_id);

-- Journal : une ligne par événement, jamais modifiée ensuite.
CREATE TABLE historique_alertes (
    id             INTEGER PRIMARY KEY,
    alerte_id      INTEGER NOT NULL REFERENCES alertes (id),
    date           TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    evenement      TEXT    NOT NULL
                       CHECK (evenement IN ('CREATION', 'MISE_A_JOUR', 'CONFIRMEE', 'REJETEE')),
    score          INTEGER NOT NULL,
    utilisateur_id INTEGER REFERENCES utilisateurs (id),  -- NULL : le moteur
    commentaire    TEXT
);
CREATE INDEX idx_historique_alerte ON historique_alertes (alerte_id);

-- Version du schéma, vérifiée à l'ouverture (voir importer_csv.py). La suite est
-- appliquée juste après : migration_v3.sql (journal), migration_v4.sql (notifications)
-- migration_v5.sql (index), migration_v6.sql (barème du score) et migration_v7.sql (statuts,
-- nouvelles règles, analyse incrémentale).
PRAGMA user_version = 2;
