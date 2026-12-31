"""Chiffres du tableau de bord et de l'administration."""
import bareme

JOURS = 31
# Niveaux de risque, d'après le score minimum. Valeurs initiales : les seuils en vigueur sont
# ceux du barème actif (lire_niveaux), que l'administrateur peut changer.
NIVEAUX = bareme.INITIAL.niveaux

LIBELLES = {"compte_vide": "Compte vidé", "fractionnement": "Fractionnement",
            "compte_mule": "Compte mule", "montant_inhabituel": "Montant inhabituel",
            "circuit": "Circuit", "hausse_activite": "Hausse d'activité",
            "nouveaux_partenaires": "Nouveaux partenaires", "modele": "Modèle seul"}


def lire_niveaux(conn):
    return bareme.lire(conn).niveaux


def niveau_de(score, niveaux=NIVEAUX):
    return next({"code": c, "nom": n} for c, n, minimum in niveaux if score >= minimum)


def compter_niveaux(conn):
    """Alertes à traiter (nouvelles ou en cours), par niveau de risque."""
    niveaux = lire_niveaux(conn)
    totaux = {c: 0 for c, _, _ in niveaux}
    for score, n in conn.execute("SELECT score, COUNT(*) FROM alertes "
                                 "WHERE statut IN ('NOUVELLE', 'EN_COURS') GROUP BY score"):
        totaux[niveau_de(score, niveaux)["code"]] += n
    return [{"code": c, "nom": n, "nombre": totaux[c]} for c, n, _ in niveaux]


def alertes_voisines(conn, score, step, id_):
    """Alertes à traiter juste avant et juste après, dans l'ordre de priorité."""
    cle = {"score": score, "step": step, "id": id_}
    requete = """SELECT id FROM alertes WHERE statut IN ('NOUVELLE', 'EN_COURS') AND
                 (-score, step, id) {} (-:score, :step, :id)
                 ORDER BY score {}, step {}, id {} LIMIT 1"""
    avant = conn.execute(requete.format("<", "ASC", "DESC", "DESC"), cle).fetchone()
    apres = conn.execute(requete.format(">", "DESC", "ASC", "ASC"), cle).fetchone()
    return avant and avant[0], apres and apres[0]


def resumer(conn):
    statuts = dict(conn.execute("SELECT statut, COUNT(*) FROM alertes GROUP BY statut"))
    # Une alerte clôturée garde sa décision : elle compte encore comme confirmée ou rejetée.
    decisions = dict(conn.execute("SELECT decision, COUNT(*) FROM alertes "
                                  "WHERE decision IS NOT NULL GROUP BY decision"))
    types = conn.execute(
        """SELECT type, COUNT(*), SUM(statut IN ('NOUVELLE', 'EN_COURS')) FROM alertes
           GROUP BY type ORDER BY COUNT(*) DESC, type""").fetchall()
    par_jour = dict(conn.execute(
        "SELECT (step - 1) / 24 + 1, COUNT(*) FROM alertes GROUP BY 1"))
    fin = max(par_jour, default=0)
    return {
        "transactions": conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
        "statuts": statuts, "types": types, "decisions": decisions,
        "a_traiter": statuts.get("NOUVELLE", 0) + statuts.get("EN_COURS", 0),
        # Un step = une heure simulée. Seuls les derniers jours sont montrés.
        "jours": [(j, par_jour.get(j, 0)) for j in range(max(1, fin - JOURS + 1), fin + 1)],
    }


def lire_modeles(conn):
    return conn.execute(
        """SELECT nom, algorithme, seuil, precision_score, rappel, auc_pr, actif,
                  date_entrainement FROM modeles ORDER BY actif DESC, id DESC""").fetchall()
