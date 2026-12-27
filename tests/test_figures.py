"""Tests du sous-graphe d'une alerte et de l'évolution d'un compte."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from figures import ARCS_MAX, OPERATIONS_MAX, VOISINS_MAX, evolution, sous_graphe
from importer_csv import enregistrer, importer, ouvrir_base
from moteur import analyser, expliquer, lister_alertes
from scenario1 import DEMO
from scenarios_3_et_4 import derouler
from tableau_de_bord import alertes_voisines, compter_niveaux


def op(step, orig, dest, montant=100, type_="TRANSFER", avant=0, apres=0):
    return (step, type_, montant, orig, avant, apres, dest, 0, montant, None, 0)


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = ouvrir_base(":memory:")
        self.addCleanup(self.conn.close)

    def alerte(self, compte, dans, hors=()):
        """Enregistre les opérations et une alerte portant sur les premières."""
        with self.conn:
            enregistrer(self.conn, None, [*dans, *hors])
            self.conn.execute("INSERT INTO alertes (id, type, compte, step, score, explication) "
                              "VALUES (1, 'compte_mule', ?, 1, 50, 'x')", (compte,))
            self.conn.executemany("INSERT INTO alerte_transactions VALUES (1, ?)",
                                  [(i,) for i in range(1, len(dans) + 1)])
        return sous_graphe(self.conn, 1)


class TestSousGraphe(Base):
    def x(self, g):
        return {s["compte"]: s["point"][0] for s in g["sommets"]}

    def test_mule_de_gauche_a_droite_avec_contexte(self):
        g = self.alerte("C9", [op(1, "C1", "C9"), op(2, "C2", "C9"), op(3, "C9", "C5", 200)],
                        [op(1, "C1", "M7", 5, "PAYMENT"), op(1, "C80", "C81")])
        x = self.x(g)
        self.assertEqual(x["C1"], x["C2"])
        self.assertTrue(x["C1"] < x["C9"] < x["C5"])
        self.assertEqual({s["compte"] for s in g["sommets"] if s["contexte"]}, {"M7"})
        self.assertNotIn("C80", x)  # sans lien avec l'alerte
        self.assertEqual([s["compte"] for s in g["sommets"] if s["principal"]], ["C9"])

    def test_virements_repetes_regroupes(self):
        g = self.alerte("C1", [op(i, "C1", "C2", 1000) for i in range(1, 6)])
        self.assertEqual([a["libelle"] for a in g["arcs"]], ["5 fois, 5 000"])

    def test_circuit_en_cercle_et_aller_retour(self):
        g = self.alerte("C1", [op(1, "C1", "C2"), op(2, "C2", "C3"), op(3, "C3", "C1")])
        self.assertEqual([s["compte"] for s in g["sommets"]], ["C1", "C2", "C3"])
        self.assertEqual(len({s["point"][1] for s in g["sommets"]}), 2)

    def test_aller_retour_sans_superposition(self):
        a, b = self.alerte("C1", [op(1, "C1", "C2"), op(2, "C2", "C1")])["arcs"]
        self.assertNotEqual(a["ligne"][1], b["ligne"][1])

    def test_taille_bornee(self):
        g = self.alerte("C9", [op(1, f"C{i}", "C9") for i in range(100, 150)],
                        [op(2, "C9", f"M{i}", 1, "PAYMENT") for i in range(20)])
        self.assertEqual(len(g["arcs"]), ARCS_MAX + VOISINS_MAX)
        # 20 flux de l'alerte, et le reste du contexte dont ces 20 mêmes flux ne font pas partie
        self.assertEqual(g["caches"], (50 - ARCS_MAX) + (20 - VOISINS_MAX))


class TestEvolution(Base):
    def test_sens_solde_et_rupture(self):
        with self.conn:
            enregistrer(self.conn, None, [
                op(2, "C1", "M1", 10, "PAYMENT", 60, 50), op(1, "C1", "C3", 60, "CASH_IN", 0, 60),
                op(3, "C1", "C2", 5, "TRANSFER", 900, 895)])
        c = evolution(self.conn, "C1")
        self.assertEqual([(o["step"], o["credit"]) for o in c["operations"]],
                         [(1, True), (2, False), (3, False)])
        self.assertEqual((c["solde"], c["recu"], c["sorti"], c["median"]), (895, 60, 15, 10))
        self.assertTrue(c["figure"]["rupture"])
        self.assertEqual(c["figure"]["solde"].count("M"), 2)  # une seule coupure
        self.assertFalse(evolution(self.conn, "C3")["operations"][0]["credit"])

    def test_marchand_inconnu_et_limite(self):
        with self.conn:
            enregistrer(self.conn, None,
                        [op(i, "C1", "M1", 0, "PAYMENT") for i in range(1, OPERATIONS_MAX + 6)])
        c = evolution(self.conn, "M1")
        self.assertIsNone(c["solde"])
        self.assertIsNone(c["figure"]["solde"])
        self.assertEqual((c["total"], len(c["operations"])), (OPERATIONS_MAX + 5, OPERATIONS_MAX))
        self.assertIsNone(evolution(self.conn, "C404"))


class TestFacteurs(unittest.TestCase):
    def test_les_signaux_redonnent_le_score(self):
        conn = ouvrir_base(":memory:")
        self.addCleanup(conn.close)
        importer(conn, DEMO)
        analyser(conn)
        alertes = lister_alertes(conn)
        for id_, type_, _, _, score, *_ in alertes:
            e = expliquer(conn, id_, type_)
            reste = 1.0
            for _, _, poids in e["signaux"]:
                reste *= 1 - poids
            self.assertEqual(round(100 * (1 - reste)), score, id_)
            self.assertEqual(bool(e["variables"]), e["signaux"][-1][2] > 0)
        # « Suivante » parcourt toutes les alertes à traiter, « précédente » revient.
        ordre = [a[0] for a in alertes]
        self.assertEqual(sum(n["nombre"] for n in compter_niveaux(conn)), len(ordre))
        for i, a in enumerate(alertes):
            self.assertEqual(alertes_voisines(conn, a[4], a[3], a[0]),
                             (ordre[i - 1] if i else None,
                              ordre[i + 1] if i + 1 < len(ordre) else None))


class TestScenarios(unittest.TestCase):
    def test_deroulement(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as s:
            derouler(d)
        self.assertEqual(s.getvalue().count("  OK  "), 10)


if __name__ == "__main__":
    unittest.main()
