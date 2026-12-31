"""Scénario 9 : notification du client et suivi de l'état d'envoi.

Usage : python scenario9.py

Les étapes passent par les vraies pages, avec une base temporaire et des coordonnées fictives.
Les emails vont à un petit serveur lancé sur cet ordinateur : rien ne sort.
"""
import email
import secrets
import socketserver
import tempfile
import threading
from email.policy import default
from pathlib import Path

from app import creer_app
from importer_csv import ouvrir_base
from journal import lire_journal
from notifications import TYPES_NOTIFIES, lister
from scenario1 import DEMO
from scenario8 import ADMIN, ANALYSTE, Navigateur, etape
from utilisateurs import creer_utilisateur

BOITE = "boite-de-test@exemple.invalid"
# Un virement de tout le solde : le modèle le juge à risque élevé.
VIREMENT = {"step": "740", "type": "TRANSFER", "amount": "5000", "oldbalanceOrg": "5000",
            "oldbalanceDest": "0"}


class _Echange(socketserver.StreamRequestHandler):
    """Le minimum du protocole SMTP."""

    def handle(self):
        def dire(texte):
            self.wfile.write(texte.encode() + b"\r\n")
        dire("220 serveur de test")
        while ligne := self.rfile.readline():
            mot = ligne[:4].upper()
            if mot == b"QUIT":
                dire("221 au revoir")
                return
            if mot == b"RCPT" and any(a.encode() in ligne for a in self.server.refusees):
                dire("550 adresse inconnue")
            elif mot == b"DATA":
                dire("354 continuer")
                lignes = []
                while (ligne := self.rfile.readline()) not in (b".\r\n", b""):
                    lignes.append(ligne)
                self.server.recus.append(email.message_from_bytes(b"".join(lignes),
                                                                  policy=default))
                dire("250 recu")
            else:
                dire("250 ok")


class ServeurTest(socketserver.ThreadingTCPServer):
    """Serveur SMTP local : garde les emails dans recus et refuse les adresses de refusees."""
    daemon_threads = True

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), _Echange)
        self.recus, self.refusees = [], set()
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def reglages(self):
        return {"hote": "127.0.0.1", "port": self.server_address[1], "utilisateur": None,
                "mot_de_passe": "", "expediteur": "alertes@exemple.invalid", "boite_de_test": BOITE}

    def arreter(self):
        self.shutdown()
        self.server_close()


def derouler(dossier):
    mdp = secrets.token_urlsafe(12)
    chemin = Path(dossier) / "scenario9.db"
    conn = ouvrir_base(chemin)
    serveur = ServeurTest()
    canal = {"smtp": None}
    try:
        creer_utilisateur(conn, "Admin démo", ADMIN, mdp, "ADMIN")
        creer_utilisateur(conn, "Analyste démo", ANALYSTE, mdp, "ANALYSTE")
        app = creer_app(chemin, Path(dossier) / "rejets", lire_smtp=lambda: canal["smtp"])
        admin, analyste = Navigateur(app), Navigateur(app)
        admin.se_connecter(ADMIN, mdp)
        analyste.se_connecter(ANALYSTE, mdp)

        def virer(emetteur, dest):
            r = analyste.envoyer("/transactions/nouvelle", nameOrig=emetteur, nameDest=dest,
                                 **VIREMENT)
            return r.status_code, lister(conn, limite=1)[0]

        print("1. Déclenchement, par le canal simulé")
        with DEMO.open("rb") as f:
            analyste.envoyer("/transactions/import", fichier=(f, DEMO.name))
        envois = lister(conn, limite=1000)
        attendues = conn.execute(
            f"SELECT COUNT(*) FROM alertes WHERE score >= 80 AND type IN "
            f"({','.join('?' * len(TYPES_NOTIFIES))})", TYPES_NOTIFIES).fetchone()[0]
        etape("une notification par alerte à risque élevé", len(envois), attendues)
        etape("toutes sont envoyées, en simulation",
              {(n["statut"], n["canal"]) for n in envois}, {("ENVOYEE", "SIMULATION")})
        etape("aucun email n'est parti", len(serveur.recus), 0)

        print("2. Contenu et suivi")
        n = envois[-1]
        print("\n      " + n["message"].strip().replace("\n", "\n      ") + "\n")
        etape("le message n'affirme pas de fraude et masque le compte",
              ("pas d'une fraude confirmée" in n["message"], n["compte"] in n["message"]),
              (True, False))
        page = analyste.ouvrir(f"/alertes/{n['alerte_id']}").get_data(as_text=True)
        etape("l'analyste voit la notification dans l'alerte", n["adresse"] in page, True)

        print("3. Email vers la boîte de test, puis panne")
        canal["smtp"] = serveur.reglages
        _, n = virer("C7001", "C7002")
        etape("l'email arrive dans la boîte de test",
              (n["statut"], [m["To"] for m in serveur.recus]), ("ENVOYEE", [BOITE]))
        serveur.arreter()
        code, n = virer("C7003", "C7004")
        etape("en panne, la transaction et son alerte sont quand même enregistrées",
              (code, n["compte"]), (302, "C7003"))
        etape(f"l'échec est tracé : {n['erreur']}", n["statut"], "ECHEC")

        print("4. Relance par l'administrateur")
        serveur = ServeurTest()
        canal["smtp"] = serveur.reglages
        etape("l'analyste ne peut pas relancer",
              analyste.envoyer("/notifications/envoyer").status_code, 403)
        admin.envoyer("/notifications/envoyer")
        admin.envoyer("/notifications/envoyer")
        etape("deux relances n'envoient qu'un seul email",
              (len(serveur.recus), lister(conn, "ECHEC")), (1, []))
        etape("les relances sont dans le journal d'activité",
              len(lire_journal(conn, "ENVOI_NOTIFICATIONS")), 2)
    finally:
        serveur.arreter()
        conn.close()


def main():
    print("Scénario 9 : notification du client")
    with tempfile.TemporaryDirectory() as dossier:
        derouler(dossier)


if __name__ == "__main__":
    main()
