-- Version 4 : notifications des clients et état de leur envoi. Appliqué par ouvrir_base après
-- migration_v3.sql ; les données existantes ne changent pas.
BEGIN IMMEDIATE;

CREATE TABLE notifications (
    id             INTEGER PRIMARY KEY,
    alerte_id      INTEGER NOT NULL UNIQUE REFERENCES alertes (id),  -- une seule par alerte
    adresse        TEXT    NOT NULL,                -- fictive, ou boîte de test
    message        TEXT    NOT NULL,                -- texte exact, gardé comme preuve
    canal          TEXT    CHECK (canal IN ('SIMULATION', 'EMAIL')),  -- NULL : jamais tentée
    date_creation  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,        -- UTC
    statut         TEXT    NOT NULL DEFAULT 'EN_ATTENTE'
                       CHECK (statut IN ('EN_ATTENTE', 'EN_COURS', 'ENVOYEE', 'ECHEC')),
    tentatives     INTEGER NOT NULL DEFAULT 0 CHECK (tentatives >= 0),
    date_tentative TEXT,                            -- la dernière
    erreur         TEXT,
    -- Un échec a toujours une raison, un envoi réussi n'en a pas.
    CHECK ((statut = 'ECHEC') = (erreur IS NOT NULL))
);
CREATE INDEX idx_notifications_statut ON notifications (statut);

PRAGMA user_version = 4;
COMMIT;
