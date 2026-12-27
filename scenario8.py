"""Scénario 8 : connexion, rôles et journal d'activité.

Usage : python scenario8.py

Les étapes passent par les vraies pages de l'application, avec une base temporaire :
fraude.db n'est pas touchée.
"""
import re
import secrets
import sqlite3
import tempfile
from pathlib import Path

from app import creer_app
from importer_csv import importer, ouvrir_base
from journal import lire_journal
from moteur import analyser, lister_alertes
from scenario1 import DEMO
from utilisateurs import creer_utilisateur

ADMIN, ANALYSTE = "admin@exemple.invalid", "analyste@exemple.invalid"


class Navigateur:
    """Un utilisateur devant son navigateur : garde ses cookies et le jeton des formulaires."""

    def __init__(self, app):
        self.client = app.test_client()

    def ouvrir(self, page):
        return self.client.get(page)

    def envoyer(self, page, formulaire="/mot-de-passe", **champs):
        html = self.client.get(formulaire, follow_redirects=True).get_data(as_text=True)
        jeton = re.search(r'name="csrf" value="([^"]+)"', html)[1]
        return self.client.post(page, data={"csrf": jeton, **champs})

    def se_connecter(self, email, mot_de_passe):
        """Vrai si la connexion est acceptée."""
        r = self.envoyer("/connexion", "/connexion", email=email, mot_de_passe=mot_de_passe)
        return r.status_code == 302


def etape(texte, obtenu, attendu):
    if obtenu != attendu:
        raise SystemExit(f"ÉCHEC : {texte} (obtenu {obtenu!r}, attendu {attendu!r})")
    print(f"  OK  {texte}")


def derouler(chemin):
    mdp_admin, mdp_analyste = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
    conn = ouvrir_base(chemin)
    try:
        importer(conn, DEMO)
        analyser(conn)
        creer_utilisateur(conn, "Admin démo", ADMIN, mdp_admin, "ADMIN")
        alerte = lister_alertes(conn)[0][0]
        app = creer_app(chemin)
        admin, analyste = Navigateur(app), Navigateur(app)

        print("1. Connexion")
        etape("sans connexion, les alertes renvoient à l'écran de connexion",
              analyste.ouvrir("/alertes").headers.get("Location"), "/connexion")
        etape("l'administrateur se connecte", admin.se_connecter(ADMIN, mdp_admin), True)
        admin.envoyer("/utilisateurs", nom="Analyste démo", email=ANALYSTE,
                      mot_de_passe=mdp_analyste, role="ANALYSTE")
        etape("un mauvais mot de passe est refusé",
              analyste.se_connecter(ANALYSTE, "mauvais-mot-de-passe"), False)
        etape("l'analyste créé par l'administrateur se connecte",
              analyste.se_connecter(ANALYSTE, mdp_analyste), True)

        print("2. Rôles")
        etape("l'analyste ne peut pas lire le journal",
              analyste.ouvrir("/journal").status_code, 403)
        etape("l'administrateur ne peut pas décider d'une alerte",
              admin.envoyer(f"/alertes/{alerte}/decision", decision="REJETEE").status_code, 403)
        analyste.envoyer(f"/alertes/{alerte}/decision", decision="CONFIRMEE",
                         commentaire="Fraude confirmée")
        etape(f"l'analyste confirme l'alerte {alerte}", conn.execute(
            "SELECT statut FROM alertes WHERE id = ?", (alerte,)).fetchone()[0], "CONFIRMEE")

        print("3. Compte désactivé")
        id_ = conn.execute("SELECT id FROM utilisateurs WHERE email = ?", (ANALYSTE,)).fetchone()[0]
        admin.envoyer(f"/utilisateurs/{id_}/desactiver")
        etape("la session déjà ouverte de l'analyste est fermée",
              analyste.ouvrir("/alertes").headers.get("Location"), "/connexion")
        etape("l'analyste ne peut plus se connecter",
              analyste.se_connecter(ANALYSTE, mdp_analyste), False)

        print("4. Journal d'activité")
        etape("l'administrateur lit le journal", admin.ouvrir("/journal").status_code, 200)
        try:
            conn.execute("DELETE FROM journal_activite")
            refus = False
        except sqlite3.IntegrityError:
            refus = True
        etape("effacer le journal est refusé par la base", refus, True)
        conn.rollback()
        print()
        lignes = lire_journal(conn)
        for date, action, auteur, cible, details in reversed(lignes):
            print(f"  {date}  {action:<21}{auteur or 'non connecté':<26}{cible or '-':<26}"
                  f"{details or ''}")
        return [ligne[1] for ligne in reversed(lignes)]
    finally:
        conn.close()


def main():
    with tempfile.TemporaryDirectory() as dossier:
        derouler(Path(dossier) / "scenario8.db")


if __name__ == "__main__":
    main()
