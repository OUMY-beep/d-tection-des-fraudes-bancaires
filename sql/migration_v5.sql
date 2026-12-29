-- Version 5 : index pour les gros volumes. Appliqué par ouvrir_base après migration_v4.sql ;
-- les données existantes ne changent pas. Mesuré avec EXPLAIN QUERY PLAN : sans eux, les
-- filtres par heure simulée, par type et par import parcourent toute la table.
BEGIN IMMEDIATE;

-- Fenêtres de temps des règles et dernier step connu.
CREATE INDEX idx_transactions_step ON transactions (step);
-- Filtre par type (liste des transactions, virements et retraits notés par le modèle).
CREATE INDEX idx_transactions_type_step ON transactions (type, step);
-- Lignes d'un import, et saisies manuelles (import_id NULL).
CREATE INDEX idx_transactions_import ON transactions (import_id);
-- File des alertes dans l'ordre d'affichage : plus de tri temporaire.
DROP INDEX idx_alertes_statut;
CREATE INDEX idx_alertes_priorite ON alertes (statut, score DESC, step, id);

PRAGMA user_version = 5;
COMMIT;
