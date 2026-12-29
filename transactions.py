"""Transactions : recherche, détail et saisie manuelle."""
from importer_csv import enregistrer, valider
from journal import noter
from moteur import analyser

CHAMPS = {"step": "heure", "type": "type", "amount": "montant", "nameOrig": "émetteur",
          "oldbalanceOrg": "solde de l'émetteur", "nameDest": "destinataire",
          "oldbalanceDest": "solde du destinataire"}
NOMBRES = ("amount", "oldbalanceOrg", "oldbalanceDest")

SELECTION = """SELECT t.id, t.step, t.type, t.montant, t.compte_orig, t.ancien_solde_orig,
                      t.nouveau_solde_orig, t.compte_dest, t.ancien_solde_dest,
                      t.nouveau_solde_dest, p.probabilite, p.fraude_predite, m.seuil,
                      (SELECT COUNT(*) FROM alerte_transactions AS l
                       WHERE l.transaction_id = t.id) AS alertes
               FROM transactions AS t
               LEFT JOIN modeles AS m ON m.actif = 1
               LEFT JOIN predictions AS p ON p.transaction_id = t.id AND p.modele_id = m.id"""


class SaisieInvalide(Exception):
    def __init__(self, erreurs):
        super().__init__(" ; ".join(erreurs))
        self.erreurs = erreurs


def _dictionnaires(curseur):
    noms = [c[0] for c in curseur.description]
    return [dict(zip(noms, ligne)) for ligne in curseur]


def lister_transactions(conn, type_=None, compte=None, signalees=False, limite=50, debut=0):
    """Dernières transactions enregistrées d'abord."""
    conditions, valeurs = [], []
    if type_:
        conditions.append("t.type = ?")
        valeurs.append(type_)
    if compte:
        conditions.append("(t.compte_orig = ? OR t.compte_dest = ?)")
        valeurs += [compte, compte]
    if signalees:
        conditions.append("t.id IN (SELECT transaction_id FROM alerte_transactions)")
    filtre = " WHERE " + " AND ".join(conditions) if conditions else ""
    return _dictionnaires(conn.execute(
        f"{SELECTION}{filtre} ORDER BY t.id DESC LIMIT ? OFFSET ?", [*valeurs, limite, debut]))


def lire_transaction(conn, id_):
    trouvees = _dictionnaires(conn.execute(f"{SELECTION} WHERE t.id = ?", (id_,)))
    return trouvees[0] if trouvees else None


def alertes_de(conn, id_):
    return conn.execute(
        """SELECT a.id, a.type, a.score, a.statut, a.explication FROM alertes AS a
           JOIN alerte_transactions AS l ON l.alerte_id = a.id
           WHERE l.transaction_id = ? ORDER BY a.score DESC, a.id""", (id_,)).fetchall()


def soumettre(conn, utilisateur_id, saisie):
    """Valide, enregistre et analyse une transaction saisie. Renvoie son numéro.

    Les soldes après l'opération sont calculés : l'analyste ne connaît que ceux d'avant.
    Conventions de PaySim, vérifiées sur le fichier : un CASH_IN est un dépôt d'espèces chez un
    agent, il crédite donc l'émetteur (le client) et débite le destinataire (l'agent) ; les
    autres types débitent l'émetteur et créditent le destinataire. PaySim ne suit pas le solde
    des marchands (comptes M) : il reste tel quel.
    """
    ligne = {c: str(saisie.get(c, "")).strip() for c in CHAMPS}
    for c in NOMBRES:
        ligne[c] = "".join(ligne[c].split()).replace(",", ".")
    for c in ("nameOrig", "nameDest"):
        ligne[c] = ligne[c].upper()
    valeurs, erreurs = valider({**ligne, "newbalanceOrig": "0", "newbalanceDest": "0"})
    if erreurs:
        raise SaisieInvalide([" : ".join([CHAMPS.get(champ, champ), *reste])
                              for champ, *reste in (e.split(" : ") for e in erreurs)])
    step, type_, montant, orig, solde_orig, _, dest, solde_dest, *_ = valeurs
    sens = 1 if type_ == "CASH_IN" else -1  # un dépôt crédite l'émetteur
    apres_dest = solde_dest if dest.startswith("M") else max(0.0, solde_dest - sens * montant)
    complete = (step, type_, montant,
                orig, solde_orig, max(0.0, solde_orig + sens * montant),
                dest, solde_dest, apres_dest, None, 0)
    with conn:
        enregistrer(conn, None, [complete])
        id_ = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        noter(conn, "SAISIE_TRANSACTION", utilisateur_id, details=f"transaction {id_}")
    analyser(conn)
    return id_
