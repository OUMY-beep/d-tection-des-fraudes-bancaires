"""Moteur : calcule les scores, crée les alertes et tient leur historique.

Usage :
    python moteur.py analyser
    python moteur.py alertes [--compte C123] [--statut NOUVELLE]
    python moteur.py historique 12
    python moteur.py traiter 12 CONFIRMEE --email analyste@exemple.ma [--commentaire "..."]

La commande traiter demande le mot de passe de l'analyste.

Le score (0 à 100) sert à classer les alertes par priorité : ce n'est pas une
probabilité de fraude.
"""
import argparse
import getpass
import json
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import joblib
import pandas as pd

from detecteurs import analyser as appliquer_regles
from detecteurs import lire_operations
from importer_csv import BASE, RACINE, ouvrir_base
from journal import noter
from motifs import motiver, parts
from notifications import mettre_en_attente
from utilisateurs import ActionRefusee, se_connecter
from variables import TYPES_CONCERNES, calculer_variables

MODELE = RACINE / "modeles" / "modele_fraude.joblib"
METRIQUES = RACINE / "modeles" / "metriques.json"

# Poids de chaque règle : choix métier, à ajuster avec les décisions des analystes.
POIDS = {"compte_vide": 0.80, "compte_mule": 0.80, "circuit": 0.70,
         "fractionnement": 0.60, "montant_inhabituel": 0.50}


@dataclass
class Bilan:
    predictions: int = 0
    creees: list = field(default_factory=list)  # numéros des alertes
    mises_a_jour: list = field(default_factory=list)


def poids_modele(probabilite, seuil):
    """0 sous le seuil ; à partir du seuil, de 0,5 à 1."""
    if probabilite is None or probabilite < seuil:
        return 0.0
    return 0.5 + 0.5 * (probabilite - seuil) / (1 - seuil) if seuil < 1 else 1.0


def calculer_score(type_alerte, probabilite, seuil):
    """Combine la règle et le modèle : deux signaux d'accord donnent un score plus haut.

    Sous son seuil, le modèle n'apporte rien ; à partir du seuil, il pèse de 0,5 à 1.
    """
    regle = POIDS.get(type_alerte, 0.0)
    modele = poids_modele(probabilite, seuil)
    return round(100 * (1 - (1 - regle) * (1 - modele)))


def enregistrer_modele(conn, m):
    """Inscrit le modèle sauvegardé dans la base et en fait le seul modèle actif."""
    ligne = conn.execute("SELECT id, actif FROM modeles WHERE nom = ? AND version = ?",
                         (m["nom"], m["date"])).fetchone()
    if ligne and ligne[1]:
        return ligne[0]
    conn.execute("UPDATE modeles SET actif = 0 WHERE actif = 1")
    if ligne:
        conn.execute("UPDATE modeles SET actif = 1 WHERE id = ?", (ligne[0],))
        return ligne[0]
    test = {}
    if METRIQUES.exists():
        metriques = json.loads(METRIQUES.read_text(encoding="utf-8"))
        if metriques["date"] == m["date"]:
            test = metriques["modeles"][m["nom"]]["test"]
    return conn.execute(
        """INSERT INTO modeles (nom, version, algorithme, seuil, precision_score, rappel,
                                auc_pr, actif, date_entrainement)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (m["nom"], m["date"], type(m["modele"]).__name__, m["seuil"], test.get("precision"),
         test.get("rappel"), test.get("auc_pr"), m["date"])).lastrowid


def predire(conn, m, modele_id):
    """Note les transactions que ce modèle n'a pas encore vues."""
    df = pd.read_sql_query(
        f"""SELECT t.id, t.type, t.montant AS amount, t.ancien_solde_orig AS oldbalanceOrg,
                   t.ancien_solde_dest AS oldbalanceDest
            FROM transactions AS t
            LEFT JOIN predictions AS p ON p.transaction_id = t.id AND p.modele_id = ?
            WHERE p.id IS NULL AND t.type IN ({','.join('?' * len(TYPES_CONCERNES))})""",
        conn, params=[modele_id, *TYPES_CONCERNES])
    if df.empty:
        return 0
    proba = m["modele"].predict_proba(calculer_variables(df)[m["variables"]])[:, 1]
    conn.executemany(
        """INSERT INTO predictions (transaction_id, modele_id, probabilite, fraude_predite)
           VALUES (?, ?, ?, ?)""",
        [(i, modele_id, p, int(p >= m["seuil"]))
         for i, p in zip(df["id"].tolist(), proba.tolist())])
    return len(df)


def journaliser(conn, alerte_id, evenement, score, utilisateur_id=None, commentaire=None):
    conn.execute(
        """INSERT INTO historique_alertes (alerte_id, evenement, score, utilisateur_id,
                                           commentaire) VALUES (?, ?, ?, ?, ?)""",
        (alerte_id, evenement, score, utilisateur_id, commentaire))


def lier(conn, alerte_id, transactions):
    conn.executemany("INSERT OR IGNORE INTO alerte_transactions VALUES (?, ?)",
                     [(alerte_id, t) for t in transactions])


def signaler(conn, bilan, type_, compte, step, transactions, explication, score):
    """Crée l'alerte, ou complète celle qui existe déjà pour le même cas."""
    transactions = set(transactions)
    marques = ",".join("?" * len(transactions))
    existantes = conn.execute(
        f"""SELECT DISTINCT a.id, a.statut FROM alertes AS a
            JOIN alerte_transactions AS l ON l.alerte_id = a.id
            WHERE a.type = ? AND l.transaction_id IN ({marques})""",
        (type_, *transactions)).fetchall()
    connues = {t for a, _ in existantes for (t,) in conn.execute(
        "SELECT transaction_id FROM alerte_transactions WHERE alerte_id = ?", (a,))}
    if transactions <= connues:
        return
    ouverte = next((a for a, statut in existantes if statut == "NOUVELLE"), None)
    if ouverte:
        conn.execute("UPDATE alertes SET step = ?, score = ?, explication = ? WHERE id = ?",
                     (step, score, explication, ouverte))
        lier(conn, ouverte, transactions)
        journaliser(conn, ouverte, "MISE_A_JOUR", score, commentaire=explication)
        bilan.mises_a_jour.append(ouverte)
        return
    # Nouveau cas, ou suite d'un cas déjà traité : la décision passée n'est pas modifiée.
    alerte_id = conn.execute(
        "INSERT INTO alertes (type, compte, step, score, explication) VALUES (?, ?, ?, ?, ?)",
        (type_, compte, step, score, explication)).lastrowid
    lier(conn, alerte_id, transactions)
    journaliser(conn, alerte_id, "CREATION", score, commentaire=explication)
    bilan.creees.append(alerte_id)


def analyser(conn, chemin_modele=MODELE):
    """Prédictions, règles puis alertes, en une seule transaction SQL.

    Peut être relancé sans risque : seuls les nouveaux cas créent des alertes.
    """
    m = joblib.load(chemin_modele)
    bilan = Bilan()
    with conn:
        # Deux analyses simultanées créeraient les mêmes alertes : la seconde attend.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        modele_id = enregistrer_modele(conn, m)
        bilan.predictions = predire(conn, m, modele_id)
        for type_, detections in appliquer_regles(lire_operations(conn)).items():
            for d in detections:
                marques = ",".join("?" * len(d.transactions))
                proba = conn.execute(
                    f"""SELECT MAX(probabilite) FROM predictions
                        WHERE modele_id = ? AND transaction_id IN ({marques})""",
                    (modele_id, *d.transactions)).fetchone()[0]
                explication = d.explication
                if proba is not None and proba >= m["seuil"]:
                    explication += " ; signalé aussi par le modèle"
                signaler(conn, bilan, type_, d.compte, d.step, d.transactions, explication,
                         calculer_score(type_, proba, m["seuil"]))
        # Fraudes prédites qu'aucune alerte ne couvre.
        seules = pd.read_sql_query(
            """SELECT t.id, t.step, t.compte_orig, p.probabilite, t.type, t.montant AS amount,
                      t.ancien_solde_orig AS oldbalanceOrg, t.ancien_solde_dest AS oldbalanceDest
               FROM predictions AS p JOIN transactions AS t ON t.id = p.transaction_id
               WHERE p.modele_id = ? AND p.fraude_predite = 1 AND NOT EXISTS (
                   SELECT 1 FROM alerte_transactions AS l WHERE l.transaction_id = t.id)
               ORDER BY t.step, t.id""", conn, params=[modele_id])
        if not seules.empty:
            motifs = motiver(m["modele"], m["variables"], seules)
            for t, motif in zip(seules.itertuples(), motifs):
                signaler(conn, bilan, "modele", t.compte_orig, int(t.step), [int(t.id)],
                         f"modèle : {motif}",
                         calculer_score("modele", t.probabilite, m["seuil"]))
        mettre_en_attente(conn, [*bilan.creees, *bilan.mises_a_jour])
    return bilan


def traiter(conn, alerte_id, utilisateur_id, decision, commentaire=None):
    """Confirme ou rejette une alerte nouvelle. Une décision est définitive."""
    if decision not in ("CONFIRMEE", "REJETEE"):
        raise ActionRefusee("la décision doit être CONFIRMEE ou REJETEE")
    if not conn.execute("SELECT 1 FROM utilisateurs WHERE id = ? AND actif = 1 "
                        "AND role = 'ANALYSTE'", (utilisateur_id,)).fetchone():
        raise ActionRefusee("seul un analyste actif peut traiter une alerte")
    with conn:
        modifiees = conn.execute(
            """UPDATE alertes SET statut = ?, traitee_par = ?, commentaire = ?,
                                  date_traitement = CURRENT_TIMESTAMP
               WHERE id = ? AND statut = 'NOUVELLE'""",
            (decision, utilisateur_id, commentaire, alerte_id)).rowcount
        if not modifiees:
            raise ActionRefusee("alerte introuvable ou déjà traitée")
        score = conn.execute("SELECT score FROM alertes WHERE id = ?", (alerte_id,)).fetchone()[0]
        journaliser(conn, alerte_id, decision, score, utilisateur_id, commentaire)
        noter(conn, "DECISION_ALERTE", utilisateur_id, details=f"alerte {alerte_id} : {decision}")


@lru_cache(maxsize=1)
def _charger_modele(chemin, _modifie_le):
    return joblib.load(chemin)


def expliquer(conn, alerte_id, type_, chemin_modele=MODELE):
    """Signaux qui composent le score : [(nom, détail, poids)], et variables du modèle."""
    signaux = [("Règle", "le scénario est reconnu", POIDS[type_])] if type_ in POIDS else []
    df = pd.read_sql_query(
        """SELECT p.probabilite, m.seuil, m.nom, m.version, t.type, t.montant AS amount,
                  t.ancien_solde_orig AS oldbalanceOrg, t.ancien_solde_dest AS oldbalanceDest
           FROM alerte_transactions AS l JOIN transactions AS t ON t.id = l.transaction_id
           JOIN predictions AS p ON p.transaction_id = t.id
           JOIN modeles AS m ON m.id = p.modele_id AND m.actif = 1
           WHERE l.alerte_id = ? ORDER BY p.probabilite DESC, t.id LIMIT 1""",
        conn, params=[alerte_id])
    if df.empty:
        return {"signaux": signaux, "variables": []}
    ligne = df.iloc[0]
    poids = poids_modele(ligne["probabilite"], ligne["seuil"])
    signaux.append(("Modèle", "transaction jugée suspecte" if poids
                    else "aucune transaction jugée suspecte", float(poids)))
    variables = []
    if poids and chemin_modele.exists():
        m = _charger_modele(chemin_modele, chemin_modele.stat().st_mtime_ns)
        if (m["nom"], m["date"]) == (ligne["nom"], ligne["version"]):
            variables = parts(m["modele"], m["variables"], df)
    return {"signaux": signaux, "variables": variables}


def lister_alertes(conn, type_=None, compte=None, statut=None):
    """Alertes par priorité. Avec compte : toutes celles où il apparaît."""
    return conn.execute(
        """SELECT id, type, compte, step, score, statut, explication FROM alertes AS a
           WHERE (:type IS NULL OR type = :type) AND (:statut IS NULL OR statut = :statut)
             AND (:compte IS NULL OR compte = :compte OR EXISTS (
                 SELECT 1 FROM alerte_transactions AS l
                 JOIN transactions AS t ON t.id = l.transaction_id
                 WHERE l.alerte_id = a.id AND :compte IN (t.compte_orig, t.compte_dest)))
           ORDER BY score DESC, step, id""",
        {"type": type_, "compte": compte, "statut": statut}).fetchall()


def historique(conn, alerte_id):
    return conn.execute(
        """SELECT h.date, h.evenement, h.score, COALESCE(u.nom, 'moteur'), h.commentaire
           FROM historique_alertes AS h LEFT JOIN utilisateurs AS u ON u.id = h.utilisateur_id
           WHERE h.alerte_id = ? ORDER BY h.id""", (alerte_id,)).fetchall()


def afficher_alertes(alertes):
    print(f"{'n°':>4} {'score':>5}  {'type':<19}{'compte':<13}{'step':>4}  {'statut':<10}explication")
    for id_, type_, compte, step, score, statut, explication in alertes:
        print(f"{id_:>4} {score:>5}  {type_:<19}{compte:<13}{step:>4}  {statut:<10}{explication}")


def afficher_historique(evenements):
    for date, evenement, score, auteur, commentaire in evenements:
        print(f"  {date}  {evenement:<11} score {score:>3}  {auteur:<14} {commentaire or ''}")


def main():
    p = argparse.ArgumentParser(description="Score, alertes et historique.")
    p.add_argument("--base", type=Path, default=BASE)
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("analyser")
    a = actions.add_parser("alertes")
    a.add_argument("--compte")
    a.add_argument("--statut", choices=["NOUVELLE", "CONFIRMEE", "REJETEE"])
    a = actions.add_parser("historique")
    a.add_argument("alerte", type=int)
    a = actions.add_parser("traiter")
    a.add_argument("alerte", type=int)
    a.add_argument("decision", choices=["CONFIRMEE", "REJETEE"])
    a.add_argument("--email", required=True)
    a.add_argument("--commentaire")
    args = p.parse_args()

    conn = ouvrir_base(args.base)
    try:
        if args.action == "analyser":
            b = analyser(conn)
            print(f"{b.predictions} transactions notées, {len(b.creees)} alertes créées, "
                  f"{len(b.mises_a_jour)} mises à jour")
        elif args.action == "alertes":
            afficher_alertes(lister_alertes(conn, compte=args.compte, statut=args.statut))
        elif args.action == "historique":
            afficher_historique(historique(conn, args.alerte))
        else:
            u = se_connecter(conn, args.email, getpass.getpass("Mot de passe : "))
            if u is None:
                raise ActionRefusee("email ou mot de passe incorrect")
            traiter(conn, args.alerte, u.id, args.decision, args.commentaire)
            print("Décision enregistrée")
    except ActionRefusee as e:
        sys.exit(f"Refusé : {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
