"""Tests des notifications. Aucun email ne sort : le serveur d'envoi est local."""
import contextlib
import io
import smtplib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import notifications as n
import utilisateurs as u
from importer_csv import SCHEMA, enregistrer, ouvrir_base
from moteur import traiter
from scenario9 import BOITE, ServeurTest, derouler

MDP = "mot-de-passe-1"


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = ouvrir_base(":memory:")
        self.addCleanup(self.conn.close)
        with self.conn:
            enregistrer(self.conn, None, [
                (1, "TRANSFER", 10, "C123456", 10, 0, "C2", 0, 10, None, 0)])

    def alertes(self, *scores, type_="modele"):
        with self.conn:
            ids = [self.conn.execute(
                "INSERT INTO alertes (type, compte, step, score, explication) "
                "VALUES (?, 'C123456', 1, ?, 'x')", (type_, s)).lastrowid for s in scores]
            n.mettre_en_attente(self.conn, ids)
        return ids

    def serveur(self):
        s = ServeurTest()
        self.addCleanup(s.arreter)
        return s

    def etat(self):
        ligne = n.lister(self.conn, limite=1)[0]
        return ligne["statut"], ligne["tentatives"], ligne["erreur"]


class TestMiseEnAttente(Base):
    def test_conditions_de_signalement(self):
        a, _, b = self.alertes(80, 79, 100)
        for type_ in ("compte_mule", "circuit", "fractionnement"):  # peut-être l'auteur
            self.alertes(100, type_=type_)
        with self.conn:
            n.mettre_en_attente(self.conn, [a, b])  # déjà annoncées
        self.assertEqual([x["alerte_id"] for x in n.lister(self.conn)], [b, a])

    def test_message_prudent(self):
        self.alertes(90)
        x = n.lister(self.conn)[0]
        self.assertIn("pas d'une fraude confirmée", x["message"])
        self.assertIn("se terminant par 3456", x["message"])
        self.assertNotIn("C123456", x["message"])
        self.assertTrue(x["adresse"].endswith(".invalid"))

    def test_base_version_3_mise_a_jour(self):
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(Path(t) / "v3.db")
            c.executescript(SCHEMA.read_text("utf-8"))
            c.executescript((SCHEMA.parent / "migration_v3.sql").read_text("utf-8"))
            c.execute("INSERT INTO journal_activite (action) VALUES ('CONNEXION')")
            c.commit()
            c.close()
            c = ouvrir_base(Path(t) / "v3.db")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM journal_activite").fetchone(), (1,))
            self.assertEqual(n.lister(c), [])
            c.close()


class TestEnvoi(Base):
    def test_simulation_par_defaut(self):
        self.alertes(90)
        with mock.patch.object(n, "_connecter") as connecter:
            self.assertEqual(n.envoyer(self.conn), (1, 0))
        connecter.assert_not_called()
        self.assertEqual(self.etat(), ("ENVOYEE", 1, None))
        self.assertEqual(n.lister(self.conn)[0]["canal"], "SIMULATION")

    def test_email_vers_la_boite_de_test_sans_doublon(self):
        s = self.serveur()
        self.alertes(90)
        self.assertEqual(n.envoyer(self.conn, s.reglages), (1, 0))
        self.assertEqual(n.envoyer(self.conn, s.reglages), (0, 0))
        (m,) = s.recus
        x = n.lister(self.conn)[0]
        self.assertEqual((m["To"], x["adresse"], x["canal"]), (BOITE, BOITE, "EMAIL"))
        self.assertEqual(m.get_content().split(), x["message"].split())

    def test_lot_limite(self):
        s = self.serveur()
        self.alertes(90, 90, 90)
        with mock.patch.object(n, "LOT", 2):
            self.assertEqual([n.envoyer(self.conn, s.reglages) for _ in range(2)],
                             [(2, 0), (1, 0)])

    def test_trois_tentatives_puis_relance_manuelle(self):
        s = self.serveur()
        s.refusees.add(BOITE)
        self.alertes(90)
        bilans = [n.envoyer(self.conn, s.reglages) for _ in range(4)]
        self.assertEqual(bilans, [(0, 1)] * 3 + [(0, 0)])
        self.assertEqual(self.etat(), ("ECHEC", 3, "adresse refusée par le serveur"))
        s.refusees.clear()
        self.assertEqual(n.envoyer(self.conn, s.reglages, {1}), (1, 0))

    def test_envoi_en_cours_non_repris_sauf_interruption(self):
        self.alertes(90)
        self.assertTrue(n._reserver(self.conn, 1, "EMAIL", BOITE))
        self.assertFalse(n._reserver(self.conn, 1, "EMAIL", BOITE))
        self.assertEqual(n.envoyer(self.conn, None, {1}), (0, 0))
        with self.conn:
            self.conn.execute("UPDATE notifications SET date_tentative = "
                              "datetime('now', '-11 minutes')")
        self.assertEqual(n.envoyer(self.conn), (1, 0))

    def test_alerte_rejetee_avant_l_envoi(self):
        self.alertes(90)
        with mock.patch("utilisateurs.hacher", return_value="!"):
            ana = u.creer_utilisateur(self.conn, "Ana", "ana@x.ma", MDP, "ANALYSTE")
        traiter(self.conn, 1, ana, "REJETEE")
        self.assertEqual(n.envoyer(self.conn), (0, 1))
        self.assertIn("rejetée", self.etat()[2])

    def test_mot_de_passe_jamais_envoye_en_clair(self):
        s = self.serveur()
        self.alertes(90)
        with mock.patch.object(smtplib.SMTP, "login") as login:
            n.envoyer(self.conn, {**s.reglages, "utilisateur": "moi", "mot_de_passe": "secret"})
        login.assert_not_called()
        self.assertIn("chiffrée", self.etat()[2])


class TestReglages(unittest.TestCase):
    def test_lecture(self):
        def lire(*valeurs):
            with mock.patch("reglages.lire", return_value=list(valeurs)):
                return n.lire_smtp()
        self.assertIsNone(lire(None, "587", None, None, None, "t@x.ma"))
        self.assertIsNone(lire("h", None, "moi@x.ma", "p", None, None))  # pas de boîte de test
        r = lire("h", "465", "moi@x.ma", "p", None, "t@x.ma")
        self.assertEqual((r["port"], r["expediteur"]), (465, "moi@x.ma"))


class TestScenario9(unittest.TestCase):
    def test_deroulement(self):
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()) as s:
            derouler(t)
        self.assertEqual(s.getvalue().count("  OK  "), 11)


if __name__ == "__main__":
    unittest.main()
