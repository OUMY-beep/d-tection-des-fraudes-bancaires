"""Notifications : prévient le client d'une opération suspecte et suit l'état de l'envoi.

Usage : python notifications.py envoyer [--base fraude.db]

Le moteur met la notification en attente en même temps qu'il crée l'alerte. L'envoi se fait
ensuite : une panne de messagerie ne fait jamais perdre une alerte.
Canaux : SIMULATION par défaut (le message est enregistré, rien ne sort) ; EMAIL si .env le
règle, et toujours vers la boîte de test, jamais vers un client.
États : EN_ATTENTE, EN_COURS, ENVOYEE (acceptée par le canal, ce qui ne prouve pas qu'elle a
été lue) et ECHEC (avec sa raison).
"""
import argparse
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path

import reglages
import bareme
from importer_csv import BASE, ouvrir_base

# Conditions de signalement : risque élevé (seuil du barème actif), et compte principal qui
# paraît victime.
# Le titulaire d'un compte mule, d'un circuit ou d'un fractionnement est peut-être l'auteur :
# le prévenir l'alerterait de l'enquête. Une hausse soudaine d'activité ou des virements vers
# des inconnus font plutôt penser à un compte détourné : son titulaire peut le confirmer.
TYPES_NOTIFIES = ("compte_vide", "montant_inhabituel", "hausse_activite",
                  "nouveaux_partenaires", "modele")
OBJET = "Opération inhabituelle à vérifier sur votre compte"
TENTATIVES_AUTO = 3   # ensuite, seul un administrateur relance
LOT = 50              # emails au plus par envoi, pour ne pas bloquer la page
DELAI = 10            # secondes, pour joindre le serveur
ABANDON = 10          # minutes : un envoi EN_COURS plus ancien a été interrompu
ETATS = {"EN_ATTENTE": "En attente", "EN_COURS": "En cours", "ENVOYEE": "Envoyée",
         "ECHEC": "Échec"}
CANAUX = {None: "Aucun", "SIMULATION": "Simulation", "EMAIL": "Email de test"}
# À envoyer, ou à renvoyer si la dernière tentative a échoué ou a été interrompue.
A_ENVOYER = (f"(n.statut IN ('EN_ATTENTE', 'ECHEC') OR (n.statut = 'EN_COURS' "
             f"AND n.date_tentative < datetime('now', '-{ABANDON} minutes')))")


# --- Mise en attente, appelée par le moteur

def adresse_fictive(compte):
    """PaySim n'a pas de coordonnées. Le domaine .invalid ne peut recevoir aucun email."""
    return f"client-{compte.lower()}@exemple.invalid"


def rediger(alerte_id, compte):
    """Message prudent : aucune fraude affirmée, ni montant ni numéro de compte complet."""
    return (f"Bonjour,\n\nUne opération inhabituelle a été repérée sur votre compte se terminant "
            f"par {compte[-4:]}. Elle est en cours de vérification : à ce stade, il ne s'agit pas "
            "d'une fraude confirmée.\n\nSi vous n'êtes pas à l'origine d'une opération récente, "
            "contactez votre agence par vos moyens habituels. Nous ne vous demanderons jamais "
            f"votre mot de passe.\n\nRéférence : alerte {alerte_id}\n")


def score_minimum(conn):
    return bareme.lire(conn).seuil_eleve


def mettre_en_attente(conn, alertes):
    """Prépare la notification de chaque alerte qui remplit les conditions.

    L'appelant valide la transaction. Une alerte n'est annoncée qu'une fois.
    """
    for id_ in alertes:
        ligne = conn.execute(
            "SELECT type, compte FROM alertes WHERE id = ? AND score >= ? "
            "AND statut IN ('NOUVELLE', 'EN_COURS')",
            (id_, score_minimum(conn))).fetchone()
        if ligne and ligne[0] in TYPES_NOTIFIES:
            conn.execute("INSERT INTO notifications (alerte_id, adresse, message) VALUES (?, ?, ?) "
                         "ON CONFLICT (alerte_id) DO NOTHING",
                         (id_, adresse_fictive(ligne[1]), rediger(id_, ligne[1])))


# --- Envoi

def lire_smtp():
    """Réglages du serveur d'envoi, ou None : le canal est alors la simulation."""
    hote, port, utilisateur, mot_de_passe, expediteur, test = reglages.lire(
        "SMTP_HOTE", "SMTP_PORT", "SMTP_UTILISATEUR", "SMTP_MOT_DE_PASSE", "SMTP_EXPEDITEUR",
        "SMTP_BOITE_DE_TEST")
    if not (hote and test and (expediteur or utilisateur)):
        return None
    return {"hote": hote, "port": int(port) if port and port.isdigit() else 587,
            "utilisateur": utilisateur, "mot_de_passe": mot_de_passe or "",
            "expediteur": expediteur or utilisateur, "boite_de_test": test}


def _connecter(r):
    # « localhost » : le nom de l'ordinateur n'est pas transmis au serveur.
    options = {"local_hostname": "localhost", "timeout": DELAI}
    if r["port"] == 465:
        smtp = smtplib.SMTP_SSL(r["hote"], r["port"], context=ssl.create_default_context(),
                                **options)
    else:
        smtp = smtplib.SMTP(r["hote"], r["port"], **options)
    try:
        smtp.ehlo()
        if r["port"] != 465 and smtp.has_extn("starttls"):
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        elif r["port"] != 465 and r["utilisateur"]:
            raise smtplib.SMTPNotSupportedError("connexion non chiffrée")
        if r["utilisateur"]:
            smtp.login(r["utilisateur"], r["mot_de_passe"])
    except BaseException:
        smtp.close()
        raise
    return smtp


def _raison(e):
    """Raison d'un échec, lisible et sans information secrète."""
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "identifiants SMTP refusés"
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return "le serveur ne propose pas de connexion chiffrée"
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "adresse refusée par le serveur"
    if isinstance(e, smtplib.SMTPSenderRefused):
        return "adresse de l'expéditeur refusée par le serveur"
    if isinstance(e, ssl.SSLError):
        return "connexion chiffrée impossible (certificat ou port incorrect)"
    if isinstance(e, smtplib.SMTPResponseException):
        return f"message refusé par le serveur (code {e.smtp_code})"
    return "serveur d'envoi injoignable ou connexion interrompue"


def _email(r, message):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = f"[TEST] {OBJET}", r["expediteur"], r["boite_de_test"]
    m["Date"] = formatdate()
    m.set_content(message)
    return m


def _reserver(conn, id_, canal, adresse):
    """Passe à EN_COURS. Faux si un autre envoi l'a déjà prise : jamais deux fois le même."""
    with conn:
        return conn.execute(
            f"""UPDATE notifications AS n SET statut = 'EN_COURS', erreur = NULL, canal = ?,
                    adresse = ?, tentatives = tentatives + 1, date_tentative = CURRENT_TIMESTAMP
                WHERE id = ? AND {A_ENVOYER}""", (canal, adresse, id_)).rowcount == 1


def envoyer(conn, smtp_reglages=None, ids=None):
    """Envoie les notifications en attente. Renvoie (envoyées, échecs).

    Sans smtp_reglages, l'envoi est simulé. Avec ids : celles-là seulement, même après
    TENTATIVES_AUTO échecs.
    """
    a_faire = conn.execute(
        f"""SELECT n.id, n.message, n.tentatives, a.compte, a.decision FROM notifications AS n
            JOIN alertes AS a ON a.id = n.alerte_id WHERE {A_ENVOYER} ORDER BY n.id""").fetchall()
    a_faire = [n for n in a_faire
               if (n[2] < TENTATIVES_AUTO if ids is None else n[0] in ids)]
    canal = "EMAIL" if smtp_reglages else "SIMULATION"
    smtp = panne = None
    bilan = [0, 0]
    try:
        for id_, message, _, compte, decision in a_faire[:LOT] if smtp_reglages else a_faire:
            adresse = smtp_reglages["boite_de_test"] if smtp_reglages else adresse_fictive(compte)
            if not _reserver(conn, id_, canal, adresse):
                continue
            erreur = "alerte rejetée avant l'envoi" if decision == "REJETEE" else None
            if smtp_reglages and erreur is None and panne is None:
                try:
                    if smtp is None:
                        smtp = _connecter(smtp_reglages)
                except (OSError, smtplib.SMTPException) as e:
                    panne = _raison(e)
                else:
                    try:
                        smtp.send_message(_email(smtp_reglages, message))
                    except (OSError, smtplib.SMTPException, ValueError) as e:
                        erreur = "adresse invalide" if isinstance(e, ValueError) else _raison(e)
            erreur = erreur or panne
            with conn:
                conn.execute("UPDATE notifications SET statut = ?, erreur = ? WHERE id = ?",
                             ("ECHEC" if erreur else "ENVOYEE", erreur, id_))
            bilan[bool(erreur)] += 1
    finally:
        if smtp is not None:
            smtp.close()
    return tuple(bilan)


# --- Suivi

def lister(conn, statut=None, alerte_id=None, limite=50, debut=0):
    """Notifications, les plus récentes d'abord."""
    curseur = conn.execute(
        f"""SELECT n.*, a.compte, {A_ENVOYER} AND a.decision IS NOT 'REJETEE' AS relancable
            FROM notifications AS n JOIN alertes AS a ON a.id = n.alerte_id
            WHERE (:s IS NULL OR n.statut = :s) AND (:a IS NULL OR n.alerte_id = :a)
            ORDER BY n.id DESC LIMIT :limite OFFSET :debut""",
        {"s": statut, "a": alerte_id, "limite": limite, "debut": debut})
    noms = [c[0] for c in curseur.description]
    return [dict(zip(noms, ligne)) for ligne in curseur]


def compter(conn):
    """Nombre de notifications par état."""
    totaux = dict(conn.execute("SELECT statut, COUNT(*) FROM notifications GROUP BY statut"))
    return {etat: totaux.get(etat, 0) for etat in ETATS}


def main():
    p = argparse.ArgumentParser(description="Envoie les notifications en attente.")
    p.add_argument("action", choices=["envoyer"])
    p.add_argument("--base", type=Path, default=BASE)
    args = p.parse_args()
    smtp_reglages = lire_smtp()
    conn = ouvrir_base(args.base)
    try:
        envoyees, echecs = envoyer(conn, smtp_reglages)
    finally:
        conn.close()
    print(f"{envoyees} envoyées, {echecs} en échec ({'email' if smtp_reglages else 'simulation'})")


if __name__ == "__main__":
    main()
