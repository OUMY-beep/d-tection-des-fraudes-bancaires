"""Démonstration complète : de l'import à la décision, avec l'assistant (§10.5).

Usage :
    python demonstration.py             # répète et chronomètre toute la chaîne
    python demonstration.py --simule    # la même sans Internet
    python demonstration.py --preparer  # crée demo.db et deux comptes, pour la soutenance

La répétition passe par les vraies pages, avec une base temporaire. Elle vérifie que chaque
étape fonctionne ; le déroulé oral est dans rapport/repetition.md.
"""
import argparse
import re
import secrets
import tempfile
import time
from pathlib import Path

from app import creer_app
from assistant import client_openrouter
from importer_csv import RACINE, ouvrir_base
from scenario1 import DEMO
from scenario6 import modele_simule
from scenario8 import ADMIN, ANALYSTE, Navigateur, etape
from scenario9 import VIREMENT
from utilisateurs import creer_utilisateur

BASE_DEMO = RACINE / "demo.db"


def creer_comptes(conn, mdp):
    creer_utilisateur(conn, "Admin démo", ADMIN, mdp, "ADMIN")
    creer_utilisateur(conn, "Analyste démo", ANALYSTE, mdp, "ANALYSTE")


def preparer(chemin):
    """Base neuve : l'import se fait en direct. Ne remplace jamais une base existante."""
    if chemin.exists():
        raise SystemExit(f"{chemin.name} existe déjà : supprime-la pour repartir de zéro")
    mdp = secrets.token_urlsafe(9)
    conn = ouvrir_base(chemin)
    creer_comptes(conn, mdp)
    conn.close()
    print(f"Base prête : {chemin.name}\n  Analyste       : {ANALYSTE}\n  Administrateur : {ADMIN}\n"
          f"  Mot de passe   : {mdp} (le même pour les deux ; à noter, il n'est pas conservé)\n"
          f"Lancer : python app.py --base {chemin.name}\n"
          f"Fichier à importer : {DEMO.relative_to(RACINE)}")


def repeter(dossier, client):
    mdp = secrets.token_urlsafe(12)
    chemin = Path(dossier) / "demonstration.db"
    conn = ouvrir_base(chemin)
    debut = time.perf_counter()

    def partie(titre):
        print(f"{titre}  [{time.perf_counter() - debut:.0f} s]")

    def valeur(sql, *parametres):
        return conn.execute(sql, parametres).fetchone()[0]

    try:
        creer_comptes(conn, mdp)
        app = creer_app(chemin, Path(dossier) / "rejets", client=client)
        analyste, admin = Navigateur(app), Navigateur(app)

        def lire(page, qui=analyste):
            r = qui.ouvrir(page)
            etape(f"la page {page} s'ouvre", r.status_code, 200)
            return r.get_data(as_text=True)

        partie("1. Connexion et contrôle des accès")
        etape("les deux comptes se connectent", (analyste.se_connecter(ANALYSTE, mdp),
                                                 admin.se_connecter(ADMIN, mdp)), (True, True))
        etape("l'administrateur ne peut pas ouvrir les alertes",
              admin.ouvrir("/alertes").status_code, 403)

        partie("2. Import et analyse")
        with DEMO.open("rb") as f:
            r = analyste.envoyer("/transactions/import", fichier=(f, DEMO.name))
        etape("le fichier est importé et analysé", (
            r.status_code, valeur("SELECT COUNT(*) FROM transactions"),
            valeur("SELECT COUNT(*) FROM alertes")), (200, 5477, 119))
        lire("/")

        partie("3. Graphe et évolution d'un compte")
        alerte = valeur("SELECT MIN(id) FROM alertes WHERE type = 'compte_mule'")
        etape("le graphe de l'alerte est dessiné", 'class="figure graphe"' in lire(
            f"/alertes/{alerte}"), True)
        lire("/comptes/" + valeur(
            "SELECT compte FROM alertes WHERE type = 'montant_inhabituel' ORDER BY id"))

        partie("4. Transaction suspecte et notification")
        analyste.envoyer("/transactions/nouvelle", nameOrig="C7001", nameDest="C7002", **VIREMENT)
        etape("le client du compte C7001 est notifié, en simulation", conn.execute(
            """SELECT n.statut, n.canal FROM notifications AS n
               JOIN alertes AS a ON a.id = n.alerte_id WHERE a.compte = 'C7001'""").fetchall(),
              [("ENVOYEE", "SIMULATION")])

        partie("5. Assistant" + (" (modèle simulé)" if client is modele_simule else ""))
        r = analyste.envoyer("/assistant", "/assistant",
                             question=f"Explique-moi l'alerte {alerte}.")
        etape("la question reçoit une réponse", r.status_code, 302)
        reponse = re.findall(r'<div class="bulle">(.*?)</div>',
                             analyste.ouvrir("/assistant").get_data(as_text=True), re.S)[-1]
        compte = valeur("SELECT compte FROM alertes WHERE id = ?", alerte)
        etape("la réponse cite le bon compte", compte in reponse, True)

        partie("6. Décision et traçabilité")
        analyste.envoyer(f"/alertes/{alerte}/decision", decision="CONFIRMEE",
                         commentaire="Répétition")
        etape("la décision est dans l'historique", valeur(
            "SELECT COUNT(*) FROM historique_alertes WHERE alerte_id = ? "
            "AND evenement = 'CONFIRMEE'", alerte), 1)
        etape("elle est aussi dans le journal", "DECISION_ALERTE" in lire("/journal", admin), True)
        partie("Fin")
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Démonstration complète.")
    p.add_argument("--simule", action="store_true", help="assistant sans Internet")
    p.add_argument("--preparer", action="store_true", help="crée demo.db pour la soutenance")
    args = p.parse_args()
    if args.preparer:
        preparer(BASE_DEMO)
        return
    client = modele_simule if args.simule else client_openrouter()
    if client is None:
        raise SystemExit("Clé OpenRouter absente : voir .env.example, ou ajouter --simule")
    with tempfile.TemporaryDirectory() as dossier:
        repeter(dossier, client)


if __name__ == "__main__":
    main()
