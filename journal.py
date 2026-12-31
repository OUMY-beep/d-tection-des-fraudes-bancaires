"""Journal d'activité : qui a fait quoi, et quand.

Il complète historique_alertes, qui suit la vie de chaque alerte. Une ligne n'est
jamais modifiée ni effacée : des déclencheurs SQL l'interdisent.
"""
ACTIONS = ("CONNEXION", "ECHEC_CONNEXION", "CONNEXION_BLOQUEE", "DECONNEXION", "ACCES_REFUSE",
           "IMPORT_CSV", "SAISIE_TRANSACTION", "DECISION_ALERTE", "QUESTION_ASSISTANT", "ENVOI_NOTIFICATIONS",
           "CREATION_UTILISATEUR", "ACTIVATION", "DESACTIVATION", "CHANGEMENT_ROLE", "MOT_DE_PASSE",
           "CHANGEMENT_BAREME", "COMMENTAIRE_ALERTE")


def noter(conn, action, utilisateur_id=None, cible_id=None, details=None):
    """Ajoute une ligne. L'appelant valide la transaction, avec l'action elle-même."""
    if action not in ACTIONS:
        raise ValueError(f"action inconnue : {action}")
    conn.execute("INSERT INTO journal_activite (action, utilisateur_id, cible_id, details) "
                 "VALUES (?, ?, ?, ?)", (action, utilisateur_id, cible_id, details))


def lire_journal(conn, action=None, utilisateur_id=None, limite=50, debut=0):
    """Lignes (date, action, auteur, compte concerné, détails), les plus récentes d'abord."""
    return conn.execute(
        """SELECT j.date, j.action, a.email, c.email, j.details
           FROM journal_activite AS j
           LEFT JOIN utilisateurs AS a ON a.id = j.utilisateur_id
           LEFT JOIN utilisateurs AS c ON c.id = j.cible_id
           WHERE (:action IS NULL OR j.action = :action)
             AND (:u IS NULL OR :u IN (j.utilisateur_id, j.cible_id))
           ORDER BY j.id DESC LIMIT :limite OFFSET :debut""",
        {"action": action, "u": utilisateur_id, "limite": limite, "debut": debut}).fetchall()
