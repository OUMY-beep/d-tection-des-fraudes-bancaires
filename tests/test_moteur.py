"""Tests du score, des alertes et de l'historique."""
import csv
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from importer_csv import enregistrer, importer, ouvrir_base
from moteur import (ActionRefusee, analyser, calculer_score, commenter, compter_alertes,
                    historique, lister_alertes, traiter)
from bareme import REGLES
from scenario1 import DEMO
from tableau_de_bord import NIVEAUX, niveau_de


def virement(step, montant=9000, orig="C1", dest="C2"):
    return (step, "TRANSFER", montant, orig, 1e6, 1e6 - montant, dest, 0, montant, None, 0)


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = ouvrir_base(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executemany(
            "INSERT INTO utilisateurs (id, nom, email, mot_de_passe_hash, role, actif) "
            "VALUES (?, ?, ?, '!', ?, ?)",
            [(1, "Ana", "a@x", "ANALYSTE", 1), (2, "Adm", "b@x", "ADMIN", 1),
             (3, "Ex", "c@x", "ANALYSTE", 0)])
        self.conn.commit()

    def ajouter(self, *lignes):
        with self.conn:
            enregistrer(self.conn, None, list(lignes))

    def evenements(self, alerte):
        return [e[1] for e in historique(self.conn, alerte)]


class TestScore(unittest.TestCase):
    def test_combinaison(self):
        self.assertEqual(calculer_score("fractionnement", 0.0, 0.1), 60)
        self.assertEqual(calculer_score("fractionnement", None, 0.1), 60)
        self.assertEqual(calculer_score("modele", 0.1, 0.1), 50)
        self.assertEqual(calculer_score("modele", 1.0, 0.1), 100)
        self.assertEqual(calculer_score("compte_vide", 0.1, 0.1), 90)


class TestAlertes(Base):
    def test_relance_puis_mise_a_jour(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        self.assertEqual(len(analyser(self.conn).creees), 1)
        b = analyser(self.conn)
        self.assertEqual((b.predictions, len(b.creees), len(b.mises_a_jour)), (0, 0, 0))
        self.ajouter(virement(6))
        b = analyser(self.conn)
        self.assertEqual((b.predictions, len(b.creees), len(b.mises_a_jour)), (1, 0, 1))
        self.assertEqual(self.evenements(1), ["CREATION", "MISE_A_JOUR"])

    def test_suite_d_un_cas_traite(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        traiter(self.conn, 1, 1, "REJETEE", "ok")
        self.assertEqual(len(analyser(self.conn).creees), 0)
        self.ajouter(virement(6))
        self.assertEqual(len(analyser(self.conn).creees), 1)
        self.assertEqual([a[5] for a in sorted(lister_alertes(self.conn))],
                         ["REJETEE", "NOUVELLE"])
        self.assertEqual(self.evenements(1), ["CREATION", "REJETEE"])

    def test_decisions_refusees(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        for args in [(1, 2, "CONFIRMEE"), (1, 3, "CONFIRMEE"), (1, None, "CONFIRMEE"),
                     (1, 1, "NOUVELLE"), (99, 1, "CONFIRMEE"), (1, 1, "CLOTUREE")]:
            with self.assertRaises(ActionRefusee):
                traiter(self.conn, *args)
        traiter(self.conn, 1, 1, "CONFIRMEE")
        for statut in ("REJETEE", "EN_COURS"):
            with self.assertRaises(ActionRefusee):
                traiter(self.conn, 1, 1, statut)
        self.assertEqual(self.evenements(1), ["CREATION", "CONFIRMEE"])

    def test_cycle_complet(self):
        # NOUVELLE > EN_COURS > CONFIRMEE > CLOTUREE (cahier des charges, §8.5)
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        statut = lambda: self.conn.execute(
            "SELECT statut, decision, traitee_par FROM alertes WHERE id = 1").fetchone()
        traiter(self.conn, 1, 1, "EN_COURS")
        self.assertEqual(statut(), ("EN_COURS", None, None))
        self.assertEqual(compter_alertes(self.conn, statut="A_TRAITER"), 1)
        # Le moteur complète encore une alerte en cours d'analyse.
        self.ajouter(virement(6))
        self.assertEqual(len(analyser(self.conn).mises_a_jour), 1)
        traiter(self.conn, 1, 1, "CONFIRMEE", "Client joint")
        self.assertEqual(statut(), ("CONFIRMEE", "CONFIRMEE", 1))
        self.assertEqual(compter_alertes(self.conn, statut="A_TRAITER"), 0)
        traiter(self.conn, 1, 1, "CLOTUREE", "Dossier transmis")
        self.assertEqual(statut(), ("CLOTUREE", "CONFIRMEE", 1))
        with self.assertRaises(ActionRefusee):
            traiter(self.conn, 1, 1, "CLOTUREE")
        self.assertEqual(self.evenements(1),
                         ["CREATION", "EN_COURS", "MISE_A_JOUR", "CONFIRMEE", "CLOTUREE"])
        # La note de décision reste sur l'alerte ; celle de clôture est dans l'historique.
        self.assertEqual(self.conn.execute(
            "SELECT commentaire FROM alertes WHERE id = 1").fetchone(), ("Client joint",))
        self.assertEqual(historique(self.conn, 1)[-1][4], "Dossier transmis")

    def test_commentaire(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        commenter(self.conn, 1, 1, "  Relevé demandé à l'agence  ")
        for args in [(1, 1, ""), (1, 1, "   "), (1, 2, "admin"), (99, 1, "x"),
                     (1, 1, "x" * 1001)]:
            with self.assertRaises(ActionRefusee):
                commenter(self.conn, *args)
        self.assertEqual(self.conn.execute("SELECT statut FROM alertes").fetchone(), ("NOUVELLE",))
        dernier = historique(self.conn, 1)[-1]
        self.assertEqual((dernier[1], dernier[3], dernier[4]),
                         ("COMMENTAIRE", "Ana", "Relevé demandé à l'agence"))

    def test_analyse_incrementale(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        etat = lambda: self.conn.execute(
            "SELECT derniere_transaction FROM etat_analyse").fetchone()[0]
        self.assertEqual(etat(), 5)
        # Sans nouvelle transaction, les règles ne sont pas relancées.
        with mock.patch("moteur.appliquer_regles") as regles:
            analyser(self.conn)
        regles.assert_not_called()
        # Une transaction sans rapport : les anciennes détections ne sont pas réexaminées.
        self.ajouter(virement(50, 10, "C8", "C9"))
        with mock.patch("moteur.signaler") as signaler:
            analyser(self.conn)
        signaler.assert_not_called()
        self.assertEqual(etat(), 6)

    def test_recherche_par_compte(self):
        self.ajouter(*[virement(i) for i in range(1, 6)])
        analyser(self.conn)
        self.assertEqual(len(lister_alertes(self.conn, compte="C2")), 1)  # destinataire
        self.assertEqual(len(lister_alertes(self.conn, compte="C3")), 0)

    def test_ancienne_base_refusee(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "vieux.db"
            c = sqlite3.connect(chemin)
            c.execute("CREATE TABLE alertes (id INTEGER)")
            c.close()
            with self.assertRaisesRegex(SystemExit, "ancien schéma"):
                ouvrir_base(chemin)


class TestDemo(Base):
    def test_alertes_du_csv(self):
        importer(self.conn, DEMO)
        analyser(self.conn)
        nombre = Counter(a[1] for a in lister_alertes(self.conn))
        for type_ in REGLES:
            self.assertEqual(nombre[type_], 10, type_)
        with DEMO.open(encoding="utf-8", newline="") as f:
            fraudes = {i for i, x in enumerate(csv.DictReader(f), 1) if x["isFraud"] == "1"}
        signalees = {t for (t,) in self.conn.execute(
            "SELECT transaction_id FROM alerte_transactions")}
        self.assertEqual(signalees - fraudes, set())  # aucune fausse alerte
        # Les scénarios injectés sont complets ; seules des fraudes PaySim peuvent manquer.
        self.assertGreaterEqual(len(signalees), 347)

    def test_filtre_et_pages_en_sql(self):
        # Même résultat que filtrer puis découper en Python, sans tout charger.
        importer(self.conn, DEMO)
        analyser(self.conn)
        toutes = lister_alertes(self.conn)
        for code, _, _ in NIVEAUX:
            attendues = [a for a in toutes if niveau_de(a[4])["code"] == code]
            self.assertEqual(compter_alertes(self.conn, niveau=code), len(attendues), code)
            pages = [lister_alertes(self.conn, niveau=code, limite=7, debut=d)
                     for d in range(0, len(attendues) + 7, 7)]
            self.assertEqual([a for p in pages for a in p], attendues, code)
        self.assertEqual(compter_alertes(self.conn, type_="circuit", statut="NOUVELLE"), 10)


if __name__ == "__main__":
    unittest.main()
