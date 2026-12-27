"""Utilisateurs : mots de passe, connexion et gestion des comptes.

Usage : python utilisateurs.py creer-admin --nom "Prénom Nom" --email admin@exemple.ma

Cette commande crée le premier administrateur ; les autres comptes se créent ensuite
dans l'application. Le mot de passe est demandé au clavier, jamais en argument.
"""
import argparse
import getpass
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from importer_csv import BASE, ouvrir_base
from journal import noter

ROLES = ("ANALYSTE", "ADMIN")
LONGUEUR_MIN, LONGUEUR_MAX = 10, 128
MAX_ECHECS = 5
BLOCAGE = 15  # minutes
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# Vérifié quand l'email est inconnu : la réponse prend le même temps que pour un vrai compte.
HASH_FACTICE = generate_password_hash("compte inexistant")


class ActionRefusee(Exception):
    """L'action demandée n'est pas possible."""


@dataclass(frozen=True)
class Utilisateur:
    id: int
    nom: str
    email: str
    role: str
    actif: bool
    mot_de_passe_hash: str


def _chercher(conn, colonne, valeur):
    ligne = conn.execute(f"SELECT id, nom, email, role, actif, mot_de_passe_hash "
                         f"FROM utilisateurs WHERE {colonne} = ?", (valeur,)).fetchone()
    return Utilisateur(*ligne[:4], bool(ligne[4]), ligne[5]) if ligne else None


def lire_utilisateur(conn, id_):
    return _chercher(conn, "id", id_)


def lister_utilisateurs(conn):
    return conn.execute(
        "SELECT id, nom, email, role, actif FROM utilisateurs ORDER BY nom, id").fetchall()


def normaliser_email(email):
    return email.strip().lower()


def hacher(mot_de_passe):
    if not LONGUEUR_MIN <= len(mot_de_passe) <= LONGUEUR_MAX:
        raise ActionRefusee(f"le mot de passe doit avoir de {LONGUEUR_MIN} à {LONGUEUR_MAX} "
                            "caractères")
    return generate_password_hash(mot_de_passe)


def est_bloque(conn, id_):
    """Vrai après MAX_ECHECS échecs récents, sans connexion ni nouveau mot de passe depuis."""
    return conn.execute(
        """SELECT COUNT(*) FROM journal_activite
           WHERE cible_id = :id AND action = 'ECHEC_CONNEXION'
             AND date > datetime('now', :delai)
             AND id > COALESCE((SELECT MAX(id) FROM journal_activite WHERE cible_id = :id
                                AND action IN ('CONNEXION', 'MOT_DE_PASSE')), 0)""",
        {"id": id_, "delai": f"-{BLOCAGE} minutes"}).fetchone()[0] >= MAX_ECHECS


def se_connecter(conn, email, mot_de_passe):
    """Renvoie l'utilisateur, ou None. La raison du refus n'est écrite que dans le journal."""
    u = _chercher(conn, "email", normaliser_email(email))
    correct = check_password_hash(u.mot_de_passe_hash if u else HASH_FACTICE,
                                  mot_de_passe[:LONGUEUR_MAX + 1])
    with conn:
        if u is None:
            # La saisie n'est pas gardée : il arrive d'y taper son mot de passe par erreur.
            noter(conn, "ECHEC_CONNEXION", details="email inconnu")
        elif est_bloque(conn, u.id):
            noter(conn, "CONNEXION_BLOQUEE", cible_id=u.id, details="trop d'échecs récents")
        elif not correct:
            noter(conn, "ECHEC_CONNEXION", cible_id=u.id, details="mot de passe incorrect")
        elif not u.actif:
            noter(conn, "ECHEC_CONNEXION", cible_id=u.id, details="compte désactivé")
        else:
            noter(conn, "CONNEXION", u.id, u.id)
            return u
    return None


def creer_utilisateur(conn, nom, email, mot_de_passe, role, auteur_id=None):
    nom, email = nom.strip(), normaliser_email(email)
    if not nom or not EMAIL.fullmatch(email):
        raise ActionRefusee("nom ou email invalide")
    if role not in ROLES:
        raise ActionRefusee("rôle inconnu")
    hash_ = hacher(mot_de_passe)
    try:
        with conn:
            id_ = conn.execute(
                "INSERT INTO utilisateurs (nom, email, mot_de_passe_hash, role) "
                "VALUES (?, ?, ?, ?)", (nom, email, hash_, role)).lastrowid
            noter(conn, "CREATION_UTILISATEUR", auteur_id, id_, f"rôle {role}")
    except sqlite3.IntegrityError as e:
        raise ActionRefusee("cet email est déjà utilisé") from e
    return id_


def _cible(conn, auteur_id, id_):
    # Comme personne ne modifie son propre compte, il reste toujours un administrateur actif.
    if id_ == auteur_id:
        raise ActionRefusee("un administrateur ne peut pas modifier son propre accès")
    u = lire_utilisateur(conn, id_)
    if u is None:
        raise ActionRefusee("utilisateur introuvable")
    return u


def changer_etat(conn, auteur_id, id_, actif):
    if _cible(conn, auteur_id, id_).actif == actif:
        return
    with conn:
        conn.execute("UPDATE utilisateurs SET actif = ? WHERE id = ?", (int(actif), id_))
        noter(conn, "ACTIVATION" if actif else "DESACTIVATION", auteur_id, id_)


def changer_role(conn, auteur_id, id_, role):
    if role not in ROLES:
        raise ActionRefusee("rôle inconnu")
    ancien = _cible(conn, auteur_id, id_).role
    if ancien == role:
        return
    with conn:
        conn.execute("UPDATE utilisateurs SET role = ? WHERE id = ?", (role, id_))
        noter(conn, "CHANGEMENT_ROLE", auteur_id, id_, f"{ancien} vers {role}")


def _enregistrer_mot_de_passe(conn, auteur_id, id_, nouveau, details):
    hash_ = hacher(nouveau)
    with conn:
        conn.execute("UPDATE utilisateurs SET mot_de_passe_hash = ? WHERE id = ?", (hash_, id_))
        noter(conn, "MOT_DE_PASSE", auteur_id, id_, details)


def reinitialiser_mot_de_passe(conn, auteur_id, id_, nouveau):
    """Par un administrateur. Débloque aussi le compte."""
    _cible(conn, auteur_id, id_)
    _enregistrer_mot_de_passe(conn, auteur_id, id_, nouveau, "réinitialisé")


def changer_mot_de_passe(conn, utilisateur, ancien, nouveau):
    """Par l'utilisateur lui-même."""
    if not check_password_hash(utilisateur.mot_de_passe_hash, ancien[:LONGUEUR_MAX + 1]):
        raise ActionRefusee("mot de passe actuel incorrect")
    _enregistrer_mot_de_passe(conn, utilisateur.id, utilisateur.id, nouveau, "changé")


def main():
    p = argparse.ArgumentParser(description="Gestion des utilisateurs.")
    p.add_argument("--base", type=Path, default=BASE)
    actions = p.add_subparsers(dest="action", required=True)
    a = actions.add_parser("creer-admin")
    a.add_argument("--nom", required=True)
    a.add_argument("--email", required=True)
    args = p.parse_args()

    mot_de_passe = getpass.getpass(f"Mot de passe ({LONGUEUR_MIN} caractères minimum) : ")
    if getpass.getpass("Confirmation : ") != mot_de_passe:
        sys.exit("Refusé : les deux saisies sont différentes")
    conn = ouvrir_base(args.base)
    try:
        creer_utilisateur(conn, args.nom, args.email, mot_de_passe, "ADMIN")
    except ActionRefusee as e:
        sys.exit(f"Refusé : {e}")
    finally:
        conn.close()
    print("Administrateur créé")


if __name__ == "__main__":
    main()
