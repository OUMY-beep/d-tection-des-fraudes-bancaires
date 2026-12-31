"""Moteur : calcule les scores, crée les alertes et tient leur historique.

Usage :
    python moteur.py analyser
    python moteur.py alertes [--compte C123] [--statut A_TRAITER]
    python moteur.py historique 12
    python moteur.py traiter 12 EN_COURS --email analyste@exemple.ma [--commentaire "..."]
    python moteur.py commenter 12 "Client appelé" --email analyste@exemple.ma

Les commandes traiter et commenter demandent le mot de passe de l'analyste.

Statuts (cahier des charges, §8.5) : NOUVELLE, puis EN_COURS (prise en charge, facultative),
puis CONFIRMEE ou REJETEE (décision définitive d'un analyste), puis CLOTUREE.

Le score (0 à 100) sert à classer les alertes par priorité : ce n'est pas une
probabilité de fraude. Chaque alerte garde à part la probabilité brute du modèle, le modèle
et la version du barème (bareme.py) qui ont donné son score.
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

import bareme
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

# Poids initiaux des règles ; ceux en vigueur sont dans le barème actif de la base.
POIDS = bareme.POIDS_DEFAUT

# Changements de statut permis : nouveau statut -> statuts de départ.
TRANSITIONS = {"EN_COURS": ("NOUVELLE",), "CONFIRMEE": ("NOUVELLE", "EN_COURS"),
               "REJETEE": ("NOUVELLE", "EN_COURS"), "CLOTUREE": ("CONFIRMEE", "REJETEE")}
OUVERTS = ("NOUVELLE", "EN_COURS")  # sans décision : l'alerte reste à traiter
COMMENTAIRE_MAX = 1000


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


def calculer_score(type_alerte, probabilite, seuil, poids=POIDS):
    """Combine la règle et le modèle : deux signaux d'accord donnent un score plus haut.

    Sous son seuil, le modèle n'apporte rien ; à partir du seuil, il pèse de 0,5 à 1.
    poids : ceux du barème en vigueur.
    """
    regle = poids.get(type_alerte, 0.0)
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


def journaliser(conn, alerte_id, evenement, score, utilisateur_id=None, commentaire=None,
                probabilite=None, bareme_id=None):
    conn.execute(
        """INSERT INTO historique_alertes (alerte_id, evenement, score, utilisateur_id,
                                           commentaire, probabilite, bareme_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (alerte_id, evenement, score, utilisateur_id, commentaire, probabilite, bareme_id))


def lier(conn, alerte_id, transactions):
    conn.executemany("INSERT OR IGNORE INTO alerte_transactions VALUES (?, ?)",
                     [(alerte_id, t) for t in transactions])


@dataclass(frozen=True)
class Calcul:
    """Ce qui a produit un score : gardé avec l'alerte et dans son historique."""
    score: int
    probabilite: float | None = None
    modele_id: int | None = None
    bareme_id: int | None = None


def signaler(conn, bilan, type_, compte, step, transactions, explication, calcul):
    """Crée l'alerte, ou complète celle qui existe déjà pour le même cas."""
    c = calcul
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
    ouverte = next((a for a, statut in existantes if statut in OUVERTS), None)
    if ouverte:
        conn.execute(
            """UPDATE alertes SET step = ?, score = ?, explication = ?, probabilite = ?,
                                  modele_id = ?, bareme_id = ? WHERE id = ?""",
            (step, c.score, explication, c.probabilite, c.modele_id, c.bareme_id, ouverte))
        lier(conn, ouverte, transactions)
        journaliser(conn, ouverte, "MISE_A_JOUR", c.score, commentaire=explication,
                    probabilite=c.probabilite, bareme_id=c.bareme_id)
        bilan.mises_a_jour.append(ouverte)
        return
    # Nouveau cas, ou suite d'un cas déjà traité : la décision passée n'est pas modifiée.
    alerte_id = conn.execute(
        """INSERT INTO alertes (type, compte, step, score, explication, probabilite, modele_id,
                                bareme_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (type_, compte, step, c.score, explication, c.probabilite, c.modele_id,
         c.bareme_id)).lastrowid
    lier(conn, alerte_id, transactions)
    journaliser(conn, alerte_id, "CREATION", c.score, commentaire=explication,
                probabilite=c.probabilite, bareme_id=c.bareme_id)
    bilan.creees.append(alerte_id)


def analyser(conn, chemin_modele=MODELE):
    """Prédictions, règles puis alertes, en une seule transaction SQL.

    Peut être relancé sans risque : seuls les nouveaux cas créent des alertes. L'analyse est
    incrémentale : les règles lisent tout l'historique, dont elles ont besoin, mais seules les
    détections qui contiennent une transaction arrivée depuis la dernière analyse sont
    examinées. Sans nouvelle transaction, les règles ne sont pas relancées.
    """
    m = joblib.load(chemin_modele)
    bilan = Bilan()
    with conn:
        # Deux analyses simultanées créeraient les mêmes alertes : la seconde attend.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        modele_id = enregistrer_modele(conn, m)
        b = bareme.lire(conn)

        def calculer(type_, proba):
            return Calcul(calculer_score(type_, proba, m["seuil"], b.poids),
                          None if proba is None else float(proba),
                          None if proba is None else modele_id, b.id)

        bilan.predictions = predire(conn, m, modele_id)
        deja_vues = conn.execute(
            "SELECT derniere_transaction FROM etat_analyse WHERE id = 1").fetchone()[0]
        derniere = conn.execute("SELECT COALESCE(MAX(id), 0) FROM transactions").fetchone()[0]
        regles = {}
        if derniere > deja_vues:
            regles = {type_: [d for d in detections if max(d.transactions) > deja_vues]
                      for type_, detections in appliquer_regles(lire_operations(conn)).items()}
        probas = lire_probabilites(conn, modele_id,
                                   {t for ds in regles.values() for d in ds for t in d.transactions})
        for type_, detections in regles.items():
            for d in detections:
                proba = max((probas[t] for t in d.transactions if t in probas), default=None)
                explication = d.explication
                if proba is not None and proba >= m["seuil"]:
                    explication += " ; signalé aussi par le modèle"
                signaler(conn, bilan, type_, d.compte, d.step, d.transactions, explication,
                         calculer(type_, proba))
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
                         f"modèle : {motif}", calculer("modele", t.probabilite))
        conn.execute("UPDATE etat_analyse SET derniere_transaction = ? WHERE id = 1",
                     (derniere,))
        mettre_en_attente(conn, [*bilan.creees, *bilan.mises_a_jour])
    # Statistiques des index pour le planificateur, recalculées seulement si utile.
    conn.execute("PRAGMA optimize")
    return bilan


def lire_probabilites(conn, modele_id, ids, lot=900):
    """Probabilité du modèle pour chaque transaction donnée, en peu de requêtes."""
    ids, probas = sorted(ids), {}
    for i in range(0, len(ids), lot):
        morceau = ids[i:i + lot]
        probas.update(conn.execute(
            f"""SELECT transaction_id, probabilite FROM predictions
                WHERE modele_id = ? AND transaction_id IN ({','.join('?' * len(morceau))})""",
            (modele_id, *morceau)))
    return probas


def _verifier_analyste(conn, utilisateur_id):
    if not conn.execute("SELECT 1 FROM utilisateurs WHERE id = ? AND actif = 1 "
                        "AND role = 'ANALYSTE'", (utilisateur_id,)).fetchone():
        raise ActionRefusee("seul un analyste actif peut traiter une alerte")


def _journaliser_action(conn, alerte_id, evenement, utilisateur_id, commentaire):
    """Ajoute l'événement à l'historique de l'alerte, avec son score du moment."""
    score, probabilite, bareme_id = conn.execute(
        "SELECT score, probabilite, bareme_id FROM alertes WHERE id = ?",
        (alerte_id,)).fetchone()
    journaliser(conn, alerte_id, evenement, score, utilisateur_id, commentaire, probabilite,
                bareme_id)


def traiter(conn, alerte_id, utilisateur_id, statut, commentaire=None):
    """Change le statut d'une alerte, selon TRANSITIONS.

    EN_COURS : un analyste prend l'alerte en charge ; le moteur peut encore la compléter.
    CONFIRMEE ou REJETEE : la décision, définitive, avec son auteur et sa date.
    CLOTUREE : le dossier est fermé ; la décision reste lisible dans la colonne decision.
    """
    if statut not in TRANSITIONS:
        raise ActionRefusee("statut demandé inconnu : EN_COURS, CONFIRMEE, REJETEE ou CLOTUREE")
    if commentaire and len(commentaire) > COMMENTAIRE_MAX:
        raise ActionRefusee(f"commentaire trop long : {COMMENTAIRE_MAX} caractères au plus")
    _verifier_analyste(conn, utilisateur_id)
    departs = TRANSITIONS[statut]
    with conn:
        if statut in ("CONFIRMEE", "REJETEE"):
            requete = """UPDATE alertes SET statut = :statut, decision = :statut,
                                            traitee_par = :u, commentaire = :c,
                                            date_traitement = CURRENT_TIMESTAMP"""
        else:
            requete = "UPDATE alertes SET statut = :statut"
        # departs vient de TRANSITIONS, jamais de l'utilisateur.
        modifiees = conn.execute(
            f"{requete} WHERE id = :id AND statut IN ({','.join(repr(d) for d in departs)})",
            {"statut": statut, "u": utilisateur_id, "c": commentaire, "id": alerte_id}).rowcount
        if not modifiees:
            actuel = conn.execute("SELECT statut FROM alertes WHERE id = ?",
                                  (alerte_id,)).fetchone()
            if actuel is None:
                raise ActionRefusee("alerte introuvable")
            raise ActionRefusee(f"impossible de passer de {actuel[0]} à {statut}")
        _journaliser_action(conn, alerte_id, statut, utilisateur_id, commentaire)
        noter(conn, "DECISION_ALERTE", utilisateur_id, details=f"alerte {alerte_id} : {statut}")


def commenter(conn, alerte_id, utilisateur_id, commentaire):
    """Ajoute une observation à l'historique, sans changer le statut."""
    commentaire = (commentaire or "").strip()
    if not commentaire:
        raise ActionRefusee("le commentaire est vide")
    if len(commentaire) > COMMENTAIRE_MAX:
        raise ActionRefusee(f"commentaire trop long : {COMMENTAIRE_MAX} caractères au plus")
    _verifier_analyste(conn, utilisateur_id)
    with conn:
        if not conn.execute("SELECT 1 FROM alertes WHERE id = ?", (alerte_id,)).fetchone():
            raise ActionRefusee("alerte introuvable")
        _journaliser_action(conn, alerte_id, "COMMENTAIRE", utilisateur_id, commentaire)
        noter(conn, "COMMENTAIRE_ALERTE", utilisateur_id, details=f"alerte {alerte_id}")


@lru_cache(maxsize=1)
def _charger_modele(chemin, _modifie_le):
    return joblib.load(chemin)


def expliquer(conn, alerte_id, type_, chemin_modele=MODELE):
    """Signaux qui composent le score : [(nom, détail, poids)], et variables du modèle.

    Les poids sont ceux qui ont donné le score : barème et modèle gardés avec l'alerte, même
    si d'autres sont actifs depuis.
    """
    ligne = conn.execute("SELECT modele_id, bareme_id FROM alertes WHERE id = ?",
                         (alerte_id,)).fetchone()
    modele_id, bareme_id = ligne if ligne else (None, None)
    b = bareme.lire(conn, bareme_id)
    signaux = ([("Règle", "le scénario est reconnu", b.poids[type_])]
               if type_ in b.poids else [])
    # Sans modèle enregistré (alerte d'avant la version 6), on retombe sur le modèle actif.
    df = pd.read_sql_query(
        """SELECT p.probabilite, m.seuil, m.nom, m.version, t.type, t.montant AS amount,
                  t.ancien_solde_orig AS oldbalanceOrg, t.ancien_solde_dest AS oldbalanceDest
           FROM alerte_transactions AS l JOIN transactions AS t ON t.id = l.transaction_id
           JOIN predictions AS p ON p.transaction_id = t.id
           JOIN modeles AS m ON m.id = p.modele_id
                AND (m.id = :modele OR (:modele IS NULL AND m.actif = 1))
           WHERE l.alerte_id = :alerte ORDER BY p.probabilite DESC, t.id LIMIT 1""",
        conn, params={"modele": modele_id, "alerte": alerte_id})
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


_FILTRE_ALERTES = """FROM alertes AS a
           WHERE (:type IS NULL OR type = :type)
             AND (:statut IS NULL OR statut = :statut
                  OR (:statut = 'A_TRAITER' AND statut IN ('NOUVELLE', 'EN_COURS')))
             AND (:minimum IS NULL OR score >= :minimum) AND (:maximum IS NULL OR score < :maximum)
             AND (:compte IS NULL OR compte = :compte OR EXISTS (
                 SELECT 1 FROM alerte_transactions AS l
                 JOIN transactions AS t ON t.id = l.transaction_id
                 WHERE l.alerte_id = a.id AND :compte IN (t.compte_orig, t.compte_dest)))"""


def _criteres(conn, type_, compte, statut, niveau):
    """Paramètres du filtre ; niveau : code d'un niveau, traduit en bornes de score."""
    bornes = {"minimum": None, "maximum": None}
    if niveau is not None:
        # Seuils du barème actif, du plus haut au plus bas : la borne haute est le minimum
        # du niveau précédent.
        precedent = None
        for code, _, minimum in bareme.lire(conn).niveaux:
            if code == niveau:
                bornes = {"minimum": minimum, "maximum": precedent}
            precedent = minimum
    return {"type": type_, "compte": compte, "statut": statut, **bornes}


def lister_alertes(conn, type_=None, compte=None, statut=None, niveau=None, limite=None, debut=0):
    """Alertes par priorité. Avec compte : toutes celles où il apparaît.

    statut : un statut, ou A_TRAITER pour les alertes sans décision (NOUVELLE et EN_COURS).

    Filtre et découpage en pages sont faits par SQLite : rien d'autre n'est chargé."""
    return conn.execute(
        f"""SELECT id, type, compte, step, score, statut, explication {_FILTRE_ALERTES}
            ORDER BY score DESC, step, id LIMIT :limite OFFSET :debut""",
        {**_criteres(conn, type_, compte, statut, niveau),
         "limite": -1 if limite is None else limite, "debut": debut}).fetchall()


def compter_alertes(conn, type_=None, compte=None, statut=None, niveau=None):
    return conn.execute(f"SELECT COUNT(*) {_FILTRE_ALERTES}",
                        _criteres(conn, type_, compte, statut, niveau)).fetchone()[0]


def historique(conn, alerte_id):
    """(date, événement, score, auteur, commentaire, probabilité brute, barème)."""
    return conn.execute(
        """SELECT h.date, h.evenement, h.score, COALESCE(u.nom, 'moteur'), h.commentaire,
                  h.probabilite, h.bareme_id
           FROM historique_alertes AS h LEFT JOIN utilisateurs AS u ON u.id = h.utilisateur_id
           WHERE h.alerte_id = ? ORDER BY h.id""", (alerte_id,)).fetchall()


def afficher_alertes(alertes):
    print(f"{'n°':>4} {'score':>5}  {'type':<19}{'compte':<13}{'step':>4}  {'statut':<10}explication")
    for id_, type_, compte, step, score, statut, explication in alertes:
        print(f"{id_:>4} {score:>5}  {type_:<19}{compte:<13}{step:>4}  {statut:<10}{explication}")


def afficher_historique(evenements):
    for date, evenement, score, auteur, commentaire, proba, bareme_id in evenements:
        brute = "      -" if proba is None else f"{proba:7.1%}"
        print(f"  {date}  {evenement:<11} score {score:>3}  proba {brute}  barème {bareme_id}  "
              f"{auteur:<14} {commentaire or ''}")


def main():
    p = argparse.ArgumentParser(description="Score, alertes et historique.")
    p.add_argument("--base", type=Path, default=BASE)
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("analyser")
    a = actions.add_parser("alertes")
    a.add_argument("--compte")
    a.add_argument("--statut", choices=["A_TRAITER", *OUVERTS, *TRANSITIONS])
    a = actions.add_parser("historique")
    a.add_argument("alerte", type=int)
    a = actions.add_parser("traiter")
    a.add_argument("alerte", type=int)
    a.add_argument("statut", choices=list(TRANSITIONS))
    a.add_argument("--email", required=True)
    a.add_argument("--commentaire")
    a = actions.add_parser("commenter")
    a.add_argument("alerte", type=int)
    a.add_argument("commentaire")
    a.add_argument("--email", required=True)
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
            if args.action == "traiter":
                traiter(conn, args.alerte, u.id, args.statut, args.commentaire)
                print(f"Alerte {args.alerte} : {args.statut}")
            else:
                commenter(conn, args.alerte, u.id, args.commentaire)
                print("Commentaire ajouté")
    except ActionRefusee as e:
        sys.exit(f"Refusé : {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
