-- Version 3 : journal d'activité. Appliqué par ouvrir_base après schema.sql, et une seule
-- fois sur une base en version 2 ; les données existantes ne changent pas.
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS journal_activite (
    id             INTEGER PRIMARY KEY,
    date           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,   -- UTC
    action         TEXT NOT NULL,                             -- voir ACTIONS dans journal.py
    utilisateur_id INTEGER REFERENCES utilisateurs (id),      -- auteur ; NULL si non connecté
    cible_id       INTEGER REFERENCES utilisateurs (id),      -- compte utilisateur concerné
    details        TEXT
);
CREATE INDEX IF NOT EXISTS idx_journal_cible ON journal_activite (cible_id, action);

-- Le journal se complète mais ne se réécrit pas.
CREATE TRIGGER IF NOT EXISTS journal_sans_modification BEFORE UPDATE ON journal_activite
BEGIN SELECT RAISE(ABORT, 'le journal ne peut pas être modifié'); END;
CREATE TRIGGER IF NOT EXISTS journal_sans_suppression BEFORE DELETE ON journal_activite
BEGIN SELECT RAISE(ABORT, 'le journal ne peut pas être effacé'); END;

PRAGMA user_version = 3;
COMMIT;
