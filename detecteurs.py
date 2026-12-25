"""Cinq détecteurs fondés sur le temps et sur le graphe des comptes.

Usage : python detecteurs.py [--base fraude.db]

Les comptes sont les sommets du graphe, les opérations en sont les arcs datés.
Aucun détecteur n'utilise l'étiquette de fraude.
"""
import argparse
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import NamedTuple

from importer_csv import BASE, ouvrir_base
from motifs import nombre

# Réglages (durées en heures : 1 step = 1 heure)
VIDE_DELAI = 2            # entre le virement et le retrait
VIDE_PART_RETIREE = 0.9
FRACTION_DUREE = 24
FRACTION_NOMBRE = 5
FRACTION_PLAFOND = 10_000  # chaque virement reste sous ce montant
MULE_DUREE = 24
MULE_EMETTEURS = 4
MULE_PART_SORTIE = 0.8
INHABITUEL_HISTORIQUE = 5  # opérations antérieures nécessaires
INHABITUEL_FACTEUR = 10    # fois la médiane du compte
INHABITUEL_MINIMUM = 10_000
CIRCUIT_DUREE = 24
CIRCUIT_TAILLES = (3, 5)   # un aller-retour (2) peut être un simple remboursement
CIRCUIT_PART_CONSERVEE = 0.8


class Operation(NamedTuple):
    step: int
    id: int       # ordre d'enregistrement : départage les opérations d'une même heure
    type: str
    montant: float
    orig: str
    solde_orig: float
    dest: str


class Detection(NamedTuple):
    detecteur: str
    compte: str
    step: int
    transactions: tuple
    explication: str


class Graphe:
    """Opérations sortantes et virements entrants de chaque compte, dans l'ordre du temps."""

    def __init__(self, operations):
        self.sortants = defaultdict(list)
        self.entrants = defaultdict(list)
        for op in sorted(operations):
            self.sortants[op.orig].append(op)
            if op.type == "TRANSFER":
                self.entrants[op.dest].append(op)

    def sorties_apres(self, compte, op, step_max):
        """Opérations émises par le compte après op, jusqu'à step_max inclus."""
        sorties = self.sortants.get(compte, ())
        for s in sorties[bisect_left(sorties, op):]:
            if s.step > step_max:
                return
            yield s


def compte_vide(g):
    """Temporel : tout le solde est viré, puis retiré rapidement par le destinataire."""
    for sorties in g.sortants.values():
        for v in sorties:
            if v.type != "TRANSFER" or v.montant <= 0 or v.montant != v.solde_orig:
                continue
            for r in g.sorties_apres(v.dest, v, v.step + VIDE_DELAI):
                if r.type == "CASH_OUT" and r.montant >= VIDE_PART_RETIREE * v.montant:
                    yield Detection("compte_vide", v.orig, r.step, (v.id, r.id),
                                    f"solde de {nombre(v.montant)} viré puis retiré en "
                                    f"{r.step - v.step} h par {v.dest}")
                    break


def fractionnement(g):
    """Temporel : beaucoup de petits virements rapprochés vers un même compte."""
    for compte, sorties in g.sortants.items():
        if len(sorties) < FRACTION_NOMBRE:
            continue
        par_dest = defaultdict(list)
        for op in sorties:
            if op.type == "TRANSFER" and op.montant < FRACTION_PLAFOND:
                par_dest[op.dest].append(op)
        for dest, ops in par_dest.items():
            groupe, debut = {}, 0
            for fin, op in enumerate(ops):
                while op.step - ops[debut].step >= FRACTION_DUREE:
                    debut += 1
                if fin - debut + 1 >= FRACTION_NOMBRE:
                    groupe.update((o.id, o) for o in ops[debut:fin + 1])
            total = sum(o.montant for o in groupe.values())
            if total >= FRACTION_PLAFOND:
                yield Detection("fractionnement", compte,
                                max(o.step for o in groupe.values()), tuple(groupe),
                                f"{len(groupe)} virements sous {nombre(FRACTION_PLAFOND)} vers "
                                f"{dest}, total {nombre(total)}")


def compte_mule(g):
    """Graphe (convergence) : plusieurs émetteurs alimentent un compte, vidé ensuite."""
    for compte, entrees in g.entrants.items():
        if len(entrees) < MULE_EMETTEURS or compte not in g.sortants:
            continue
        debut = 0  # les entrées déjà signalées ne comptent plus
        for s in g.sortants[compte]:
            recues = [e for e in entrees[debut:] if e < s and s.step - e.step <= MULE_DUREE]
            emetteurs = {e.orig for e in recues}
            if len(emetteurs) < MULE_EMETTEURS:
                continue
            total = sum(e.montant for e in recues)
            sorties = [o for o in g.sorties_apres(compte, recues[0], s.step)
                       if o <= s and o.type in ("TRANSFER", "CASH_OUT")]
            sorti = sum(o.montant for o in sorties)
            if sorti >= MULE_PART_SORTIE * total:
                yield Detection("compte_mule", compte, s.step,
                                tuple(o.id for o in (*recues, *sorties)),
                                f"{nombre(total)} reçus de {len(emetteurs)} émetteurs en "
                                f"{recues[-1].step - recues[0].step} h, "
                                f"{nombre(sorti)} ressortis")
                debut = bisect_left(entrees, s)


def montant_inhabituel(g):
    """Temporel : opération très supérieure aux habitudes du compte."""
    for compte, sorties in g.sortants.items():
        for i in range(INHABITUEL_HISTORIQUE, len(sorties)):
            op = sorties[i]
            if op.type not in ("TRANSFER", "CASH_OUT") or op.montant < INHABITUEL_MINIMUM:
                continue
            habituel = median(o.montant for o in sorties[max(0, i - 50):i])
            if op.montant > INHABITUEL_FACTEUR * habituel:
                yield Detection("montant_inhabituel", compte, op.step, (op.id,),
                                f"{nombre(op.montant)} contre {nombre(habituel)} d'habitude "
                                "(médiane du compte)")


def circuit(g):
    """Graphe (cycle) : l'argent revient au compte de départ par des intermédiaires."""
    mini, maxi = CIRCUIT_TAILLES

    def prolonger(chemin):
        dernier = chemin[-1]
        for op in g.sorties_apres(dernier.dest, dernier, chemin[0].step + CIRCUIT_DUREE):
            if op.type != "TRANSFER" or not (
                    CIRCUIT_PART_CONSERVEE * dernier.montant <= op.montant <= dernier.montant):
                continue
            if op.dest == chemin[0].orig:
                if len(chemin) + 1 >= mini:
                    return [*chemin, op]
            elif len(chemin) + 1 < maxi and all(op.dest != o.orig for o in chemin):
                if trouve := prolonger([*chemin, op]):
                    return trouve
        return None

    vus = set()
    for compte, sorties in g.sortants.items():
        if compte not in g.entrants:  # aucun retour possible
            continue
        for op in sorties:
            if op.type != "TRANSFER" or op.montant <= 0 or op.id in vus:
                continue
            if chemin := prolonger([op]):
                vus.update(o.id for o in chemin)
                yield Detection("circuit", compte, chemin[-1].step,
                                tuple(o.id for o in chemin),
                                f"{nombre(op.montant)} partis, {nombre(chemin[-1].montant)} "
                                f"revenus en {chemin[-1].step - op.step} h : "
                                + " > ".join([*(o.orig for o in chemin), compte]))


DETECTEURS = [compte_vide, fractionnement, compte_mule, montant_inhabituel, circuit]


def analyser(operations):
    g = Graphe(operations)
    return {d.__name__: sorted(d(g), key=lambda x: (x.step, x.compte)) for d in DETECTEURS}


def lire_operations(conn):
    return [Operation(*ligne) for ligne in conn.execute(
        """SELECT step, id, type, montant, compte_orig, ancien_solde_orig, compte_dest
           FROM transactions""")]


def main():
    p = argparse.ArgumentParser(description="Applique les 5 détecteurs à la base.")
    p.add_argument("--base", type=Path, default=BASE)
    conn = ouvrir_base(p.parse_args().base)
    operations = lire_operations(conn)
    conn.close()
    print(f"{len(operations)} transactions analysées")
    for nom, detections in analyser(operations).items():
        print(f"\n{nom} : {len(detections)} détection(s)")
        for d in detections:
            print(f"  step {d.step:>3}  {d.compte:<12} {d.explication}")


if __name__ == "__main__":
    main()
