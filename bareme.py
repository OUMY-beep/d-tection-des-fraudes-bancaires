"""Barème du score : poids des règles et seuils des niveaux de risque, versionnés.

Chaque changement crée une version ; les alertes gardent celle qui a calculé leur score.
Un changement de poids vaut pour les scores calculés ensuite (nouvelles alertes et mises à
jour) ; un changement de seuil reclasse tout de suite les alertes, car le niveau se lit à
partir du score.
Les décisions des analystes donnent des poids suggérés ; seul un administrateur les applique.
"""
import json
from dataclasses import dataclass

from journal import noter

# Barème n° 1, puis n° 2 qui ajoute deux règles (migrations v6 et v7).
POIDS_INITIAUX = {"compte_vide": 0.80, "compte_mule": 0.80, "circuit": 0.70,
                  "fractionnement": 0.60, "montant_inhabituel": 0.50}
POIDS_NOUVELLES_REGLES = {"hausse_activite": 0.60, "nouveaux_partenaires": 0.50}
POIDS_DEFAUT = {**POIDS_INITIAUX, **POIDS_NOUVELLES_REGLES}
REGLES = tuple(POIDS_DEFAUT)
SEUILS_INITIAUX = {"eleve": 80, "moyen": 60}
NOMS_NIVEAUX = (("eleve", "Élevé"), ("moyen", "Moyen"), ("faible", "Faible"))
LONGUEUR_MOTIF = 10

# Suggestion : le poids actuel compte comme A_PRIORI décisions, puis chaque décision le tire
# vers le taux de confirmation observé. Sous DECISIONS_FIABLES, la suggestion reste indicative.
A_PRIORI = 10
DECISIONS_FIABLES = 30


class BaremeInvalide(Exception):
    def __init__(self, erreurs):
        super().__init__("; ".join(erreurs))
        self.erreurs = erreurs


@dataclass(frozen=True)
class Bareme:
    id: int
    poids: dict
    seuil_eleve: int
    seuil_moyen: int
    date: str = ""
    auteur: str = "valeurs initiales"
    motif: str = ""

    @property
    def niveaux(self):
        """(code, nom, score minimum), du plus haut au plus bas."""
        minimums = {"eleve": self.seuil_eleve, "moyen": self.seuil_moyen, "faible": 0}
        return tuple((code, nom, minimums[code]) for code, nom in NOMS_NIVEAUX)


# Valeurs par défaut, si la base n'a pas encore de barème.
INITIAL = Bareme(2, POIDS_DEFAUT, SEUILS_INITIAUX["eleve"], SEUILS_INITIAUX["moyen"])

_SELECTION = """SELECT b.id, b.poids, b.seuil_eleve, b.seuil_moyen, b.date_creation,
                       COALESCE(u.nom, 'valeurs initiales'), b.motif
                FROM baremes AS b LEFT JOIN utilisateurs AS u ON u.id = b.auteur_id"""


def _lire(ligne):
    id_, poids, eleve, moyen, date, auteur, motif = ligne
    return Bareme(id_, json.loads(poids), eleve, moyen, date, auteur, motif)


def lire(conn, id_=None):
    """Le barème actif, ou la version demandée."""
    ligne = conn.execute(f"{_SELECTION} WHERE " + ("b.id = ?" if id_ else "b.actif = 1"),
                         (id_,) if id_ else ()).fetchone()
    return _lire(ligne) if ligne else INITIAL


def versions(conn):
    """Toutes les versions, la plus récente d'abord."""
    return [_lire(l) for l in conn.execute(f"{_SELECTION} ORDER BY b.id DESC")]


def provenance(conn, bareme=None):
    """Pour chaque poids : la version où il a pris sa valeur actuelle."""
    bareme = bareme or lire(conn)
    chaine = [b for b in reversed(versions(conn)) if b.id <= bareme.id]
    origine = {}
    for regle in REGLES:
        depuis = None
        for b in chaine:
            if depuis is None or b.poids.get(regle) != depuis.poids.get(regle):
                depuis = b
        origine[regle] = depuis
    return origine


def verifier(poids, seuil_eleve, seuil_moyen, motif):
    erreurs = []
    if set(poids) != set(REGLES):
        erreurs.append("un poids par règle est attendu")
    for regle, p in poids.items():
        if not isinstance(p, (int, float)) or not 0 <= p <= 1:
            erreurs.append(f"poids de {regle} : entre 0 et 1")
    if not (isinstance(seuil_eleve, int) and isinstance(seuil_moyen, int)
            and 0 < seuil_moyen < seuil_eleve <= 100):
        erreurs.append("seuils : 0 < moyen < élevé ≤ 100, nombres entiers")
    if len((motif or "").strip()) < LONGUEUR_MOTIF:
        erreurs.append(f"motif : {LONGUEUR_MOTIF} caractères au moins, pour l'historique")
    return erreurs


def creer(conn, auteur_id, poids, seuil_eleve, seuil_moyen, motif):
    """Enregistre une nouvelle version et l'active. Renvoie son numéro."""
    poids = {r: round(float(p), 4) if isinstance(p, (int, float)) else p
             for r, p in poids.items()}
    erreurs = verifier(poids, seuil_eleve, seuil_moyen, motif)
    actuel = lire(conn)
    if not erreurs and (poids, seuil_eleve, seuil_moyen) == (
            actuel.poids, actuel.seuil_eleve, actuel.seuil_moyen):
        erreurs.append("aucune valeur n'a changé")
    if not conn.execute("SELECT 1 FROM utilisateurs WHERE id = ? AND actif = 1 "
                        "AND role = 'ADMIN'", (auteur_id,)).fetchone():
        erreurs.append("seul un administrateur actif peut changer le barème")
    if erreurs:
        raise BaremeInvalide(erreurs)
    with conn:
        conn.execute("UPDATE baremes SET actif = 0 WHERE actif = 1")
        id_ = conn.execute(
            """INSERT INTO baremes (auteur_id, poids, seuil_eleve, seuil_moyen, motif, actif)
               VALUES (?, ?, ?, ?, ?, 1)""",
            (auteur_id, json.dumps(poids), seuil_eleve, seuil_moyen, motif.strip())).lastrowid
        changes = [f"{r} {actuel.poids.get(r)} → {p}" for r, p in poids.items()
                   if actuel.poids.get(r) != p]
        if (seuil_eleve, seuil_moyen) != (actuel.seuil_eleve, actuel.seuil_moyen):
            changes.append(f"seuils {actuel.seuil_eleve}/{actuel.seuil_moyen} → "
                           f"{seuil_eleve}/{seuil_moyen}")
        noter(conn, "CHANGEMENT_BAREME", auteur_id,
              details=f"barème {id_} : {', '.join(changes)} ; {motif.strip()}")
    return id_


def suggerer(conn, bareme=None):
    """Poids suggérés par les décisions passées, règle par règle.

    Biais à garder en tête : les analystes ne jugent que les cas déjà signalés, et une
    alerte confirmée l'est souvent aussi grâce au modèle.
    """
    bareme = bareme or lire(conn)
    decisions = dict.fromkeys(REGLES, (0, 0))
    for type_, confirmees, total in conn.execute(
            """SELECT type, SUM(decision = 'CONFIRMEE'), COUNT(*) FROM alertes
               WHERE decision IS NOT NULL GROUP BY type"""):
        if type_ in decisions:
            decisions[type_] = (confirmees, total)
    resultat = []
    for regle, (confirmees, total) in decisions.items():
        actuel = bareme.poids.get(regle, POIDS_DEFAUT[regle])
        resultat.append({
            "regle": regle, "actuel": actuel, "confirmees": confirmees, "decisions": total,
            "taux": confirmees / total if total else None,
            "suggestion": round((confirmees + A_PRIORI * actuel) / (total + A_PRIORI), 2),
            "fiable": total >= DECISIONS_FIABLES})
    return resultat
