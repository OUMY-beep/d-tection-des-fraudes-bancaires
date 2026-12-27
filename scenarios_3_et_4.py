"""Scénarios 3 (compte mule) et 4 (montant inhabituel) : sous-graphe et évolution du compte.

Usage : python scenarios_3_et_4.py

Les étapes passent par les vraies pages, avec une base temporaire : fraude.db n'est
pas touchée.
"""
import secrets
import tempfile
from pathlib import Path

from app import creer_app
from figures import evolution, sous_graphe
from importer_csv import importer, ouvrir_base
from moteur import analyser, lister_alertes
from motifs import nombre
from scenario1 import DEMO
from scenario8 import ANALYSTE, Navigateur, etape
from utilisateurs import creer_utilisateur


def derouler(dossier):
    mdp = secrets.token_urlsafe(12)
    chemin = Path(dossier) / "scenarios.db"
    conn = ouvrir_base(chemin)
    try:
        importer(conn, DEMO)
        analyser(conn)
        creer_utilisateur(conn, "Analyste démo", ANALYSTE, mdp, "ANALYSTE")
        analyste = Navigateur(creer_app(chemin))
        analyste.se_connecter(ANALYSTE, mdp)

        def ouvrir(page):
            r = analyste.ouvrir(page)
            return r.status_code, r.get_data(as_text=True)

        def commencer(numero, titre, type_):
            alertes = lister_alertes(conn, type_=type_)
            id_, _, compte, *_, explication = alertes[0]
            print(f"Scénario {numero} : {titre} (alerte {id_}, compte {compte})\n"
                  f"      {explication}")
            etape("les 10 cas sont signalés", len(alertes), 10)
            code, page = ouvrir(f"/alertes/{id_}")
            etape("l'alerte montre son sous-graphe, avec un lien vers le compte",
                  code == 200 and "Sous-graphe de l'alerte" in page
                  and f"/comptes/{compte}" in page, True)
            code, page = ouvrir(f"/comptes/{compte}")
            etape("la page du compte montre l'évolution du solde et des montants",
                  code == 200 and "Solde après chaque opération" in page
                  and "Montant des opérations" in page, True)
            return sous_graphe(conn, id_), evolution(conn, compte)

        graphe, c = commencer(3, "compte mule", "compte_mule")
        x = next(s["point"][0] for s in graphe["sommets"] if s["principal"])
        emetteurs = [s for s in graphe["sommets"] if s["point"][0] < x]
        etape(f"{len(emetteurs)} émetteurs convergent vers ce compte", len(emetteurs) >= 5, True)
        etape("l'argent reçu ressort et le compte finit vide", (c["solde"], c["sorti"] > 0),
              (0, True))

        graphe, c = commencer(4, "montant inhabituel", "montant_inhabituel")
        *avant, gros = c["operations"]
        etape("les 6 petits paiements passés entourent le virement suspect",
              (len(avant), sum(a["contexte"] for a in graphe["arcs"])), (6, 6))
        plus_gros = max(o["montant"] for o in avant)
        etape(f"le virement ({nombre(gros['montant'])}) dépasse 10 fois le plus gros "
              f"paiement passé ({nombre(plus_gros)})", gros["montant"] > 10 * plus_gros, True)
    finally:
        conn.close()


def main():
    with tempfile.TemporaryDirectory() as dossier:
        derouler(dossier)


if __name__ == "__main__":
    main()
