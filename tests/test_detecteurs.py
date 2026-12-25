"""Tests des 5 détecteurs : cas injectés, puis cas proches mais légitimes."""
import csv
import sys
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from detecteurs import Operation, analyser, lire_operations
from importer_csv import importer, ouvrir_base
from scenario1 import DEMO


def ops(*lignes):
    """(step, type, montant, orig, dest[, solde]) -> opérations numérotées."""
    return [Operation(l[0], i, l[1], l[2], l[3], l[5] if len(l) > 5 else 1e6, l[4])
            for i, l in enumerate(lignes, 1)]


class TestDemo(unittest.TestCase):
    def test_chaque_cas_injecte_est_retrouve_exactement(self):
        with DEMO.open(encoding="utf-8", newline="") as f:
            lignes = list(csv.DictReader(f))
        attendus = defaultdict(lambda: defaultdict(set))
        for i, x in enumerate(lignes, 1):  # base neuve : id = numéro de ligne
            if x["id_scenario"] and x["isFraud"] == "1":
                attendus[x["scenario"]][x["id_scenario"]].add(i)
        conn = ouvrir_base(":memory:")
        self.addCleanup(conn.close)
        importer(conn, DEMO)
        resultats = analyser(lire_operations(conn))
        self.assertEqual(set(resultats), set(attendus))
        for nom, detections in resultats.items():
            self.assertEqual(len(detections), 10, nom)
            self.assertCountEqual([set(d.transactions) for d in detections],
                                  list(attendus[nom].values()), nom)


class TestCasLimites(unittest.TestCase):
    def nombre(self, detecteur, *lignes):
        return len(analyser(ops(*lignes))[detecteur])

    def test_compte_vide(self):
        v = (1, "TRANSFER", 500, "C1", "C2", 500)
        self.assertEqual(self.nombre("compte_vide", v, (3, "CASH_OUT", 500, "C2", "C3")), 1)
        self.assertEqual(self.nombre("compte_vide", v, (4, "CASH_OUT", 500, "C2", "C3")), 0)
        self.assertEqual(self.nombre("compte_vide", v, (2, "CASH_OUT", 100, "C2", "C3")), 0)
        # retrait enregistré avant le virement
        self.assertEqual(self.nombre("compte_vide", (1, "CASH_OUT", 500, "C2", "C3"), v), 0)

    def test_fractionnement(self):
        def serie(n, ecart, montant=9000):
            return [(1 + i * ecart, "TRANSFER", montant, "C1", "C2") for i in range(n)]
        self.assertEqual(self.nombre("fractionnement", *serie(5, 1)), 1)
        self.assertEqual(self.nombre("fractionnement", *serie(4, 1)), 0)
        self.assertEqual(self.nombre("fractionnement", *serie(12, 24)), 0)  # un par jour
        self.assertEqual(self.nombre("fractionnement", *serie(5, 1, 50)), 0)  # petites sommes
        self.assertEqual(self.nombre("fractionnement", *serie(5, 1, 10_000)), 0)

    def test_compte_mule(self):
        def recus(n, distincts=True):
            return [(1 + i, "TRANSFER", 1000, f"C{10 + i * distincts}", "C2") for i in range(n)]
        retrait = (6, "CASH_OUT", 3500, "C2", "C3")
        self.assertEqual(self.nombre("compte_mule", *recus(4), retrait), 1)
        self.assertEqual(self.nombre("compte_mule", *recus(4)), 0)  # l'argent reste : cagnotte
        self.assertEqual(self.nombre("compte_mule", *recus(3), retrait), 0)
        self.assertEqual(self.nombre("compte_mule", *recus(4, False), retrait), 0)
        # vidé en deux retraits
        self.assertEqual(self.nombre("compte_mule", *recus(4), (6, "CASH_OUT", 2000, "C2", "C3"),
                                     (7, "CASH_OUT", 1500, "C2", "C3")), 1)

    def test_montant_inhabituel(self):
        def passe(n, montant=500):
            return [(1 + i, "PAYMENT", montant, "C1", "M9") for i in range(n)]
        gros = (30, "TRANSFER", 50_000, "C1", "C2")
        self.assertEqual(self.nombre("montant_inhabituel", *passe(5), gros), 1)
        self.assertEqual(self.nombre("montant_inhabituel", *passe(4), gros), 0)
        self.assertEqual(self.nombre("montant_inhabituel", *passe(5, 20_000), gros), 0)

    def test_circuit(self):
        a, b = (1, "TRANSFER", 1000, "C1", "C2"), (2, "TRANSFER", 950, "C2", "C3")
        self.assertEqual(self.nombre("circuit", a, b, (3, "TRANSFER", 900, "C3", "C1")), 1)
        self.assertEqual(self.nombre("circuit", a, b, (40, "TRANSFER", 900, "C3", "C1")), 0)
        self.assertEqual(self.nombre("circuit", a, b, (3, "TRANSFER", 100, "C3", "C1")), 0)
        self.assertEqual(self.nombre("circuit", a, b, (3, "TRANSFER", 900, "C3", "C4")), 0)
        # simple remboursement
        self.assertEqual(self.nombre("circuit", a, (2, "TRANSFER", 1000, "C2", "C1")), 0)


if __name__ == "__main__":
    unittest.main()
