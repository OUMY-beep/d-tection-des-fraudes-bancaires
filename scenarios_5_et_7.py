"""Scénarios 5 (circuit) et 7 (transaction saisie à la main), dans l'application web.

Usage : python scenarios_5_et_7.py

Les étapes passent par les vraies pages, avec une base temporaire : fraude.db n'est
pas touchée.
"""
import re
import secrets
import tempfile
from pathlib import Path

from app import creer_app
from importer_csv import ouvrir_base
from journal import lire_journal
from scenario1 import DEMO
from scenario8 import ADMIN, ANALYSTE, Navigateur, etape
from utilisateurs import creer_utilisateur


def texte(reponse):
    return reponse.get_data(as_text=True)


def derouler(dossier):
    mdp = secrets.token_urlsafe(12)
    chemin = Path(dossier) / "scenarios.db"
    conn = ouvrir_base(chemin)

    def lire(sql, *valeurs):
        return conn.execute(sql, valeurs).fetchone()

    try:
        creer_utilisateur(conn, "Admin démo", ADMIN, mdp, "ADMIN")
        creer_utilisateur(conn, "Analyste démo", ANALYSTE, mdp, "ANALYSTE")
        app = creer_app(chemin, Path(dossier) / "rejets")
        admin, analyste = Navigateur(app), Navigateur(app)
        admin.se_connecter(ADMIN, mdp)
        analyste.se_connecter(ANALYSTE, mdp)

        print("Scénario 5 : un circuit")
        with DEMO.open("rb") as f:
            r = analyste.envoyer("/transactions/import", fichier=(f, DEMO.name))
        etape("l'analyste importe le fichier, 119 alertes sont créées",
              "119 alertes créées" in texte(r), True)
        page = texte(analyste.ouvrir("/alertes?type=circuit"))
        etape("la page Alertes trouve les 10 circuits", "10 alerte(s)" in page, True)
        alerte = re.search(r'href="(/alertes/\d+)"', page)[1]
        etape("le détail dessine le trajet de l'argent",
              "Sous-graphe de l'alerte" in texte(analyste.ouvrir(alerte)), True)
        analyste.envoyer(f"{alerte}/decision", decision="CONFIRMEE", commentaire="Boucle avérée")
        etape("la décision est enregistrée et visible au tableau de bord",
              re.search(r"Fraudes confirmées</dt><dd>(\d+)", texte(analyste.ouvrir("/")))[1], "1")

        print("Scénario 7 : une transaction saisie à la main")
        saisie = {"step": "740", "type": "TRANSFER", "amount": "250 000,00", "nameOrig": "C7001",
                  "oldbalanceOrg": "250000", "nameDest": "C7002", "oldbalanceDest": "0"}

        def saisir(**champs):
            """Renvoie le code de la réponse et les types d'alertes de la transaction."""
            r = analyste.envoyer("/transactions/nouvelle", **{**saisie, **champs})
            if r.status_code != 302:
                return r.status_code, None
            id_ = int(r.headers["Location"].rsplit("/", 1)[1])
            return 302, [t for (t,) in conn.execute(
                """SELECT a.type FROM alertes AS a JOIN alerte_transactions AS l
                   ON l.alerte_id = a.id WHERE l.transaction_id = ? ORDER BY a.type""", (id_,))]

        etape("un montant négatif est refusé", saisir(amount="-5"), (400, None))
        etape("un petit virement ne crée pas d'alerte",
              saisir(amount="1200", nameOrig="C7003", nameDest="C7004"), (302, []))
        etape("un virement qui vide le compte est signalé par le modèle",
              saisir(), (302, ["modele"]))
        etape("le retrait par le destinataire déclenche aussi la règle « compte vidé »",
              "compte_vide" in saisir(step="741", type="CASH_OUT", nameOrig="C7002",
                                      nameDest="C7005")[1], True)
        etape("rien n'est enregistré pour la saisie refusée",
              lire("SELECT COUNT(*) FROM transactions WHERE import_id IS NULL")[0], 3)
        etape("l'administrateur ne peut pas saisir de transaction",
              admin.envoyer("/transactions/nouvelle", **saisie).status_code, 403)
        etape("il retrouve l'import et les 3 saisies dans le journal",
              [len(lire_journal(conn, a)) for a in ("IMPORT_CSV", "SAISIE_TRANSACTION")], [1, 3])
        etape("la page Administration montre le modèle actif",
              "Régression logistique" in texte(admin.ouvrir("/administration")), True)
    finally:
        conn.close()


def main():
    with tempfile.TemporaryDirectory() as dossier:
        derouler(dossier)


if __name__ == "__main__":
    main()
