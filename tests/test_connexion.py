"""Tests de la connexion, des rôles et du journal d'activité."""
import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import moteur
import utilisateurs as u
from app import creer_app
from importer_csv import SCHEMA, enregistrer, ouvrir_base
from journal import lire_journal
from scenario8 import Navigateur, derouler

MDP = "mot-de-passe-1"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chemin = Path(tmp.name) / "t.db"
        self.conn = ouvrir_base(self.chemin)
        self.addCleanup(self.conn.close)
        self.admin = u.creer_utilisateur(self.conn, "Adm", "adm@x.ma", MDP, "ADMIN")
        self.ana = u.creer_utilisateur(self.conn, "Ana", "Ana@X.ma ", MDP, "ANALYSTE", self.admin)

    def actions(self):
        return [ligne[1] for ligne in lire_journal(self.conn)]

    def ajouter_alerte(self):
        with self.conn:
            enregistrer(self.conn, None, [(1, "TRANSFER", 10, "C1", 10, 0, "C2", 0, 10, None, 0)])
            return self.conn.execute("INSERT INTO alertes (type, compte, step, score, explication) "
                                     "VALUES ('circuit', 'C1', 1, 70, '<b>x</b>')").lastrowid


class TestUtilisateurs(Base):
    def test_mot_de_passe_hache(self):
        hash_ = u.lire_utilisateur(self.conn, self.ana).mot_de_passe_hash
        self.assertTrue(hash_.startswith("scrypt:"))
        self.assertNotIn(MDP, hash_)

    def test_creations_refusees(self):
        for args in [("B", "ANA@x.ma", MDP, "ANALYSTE"), ("B", "b@x.ma", "court", "ANALYSTE"),
                     ("B", "b@x.ma", MDP, "CHEF"), ("", "b@x.ma", MDP, "ADMIN"),
                     ("B", "pas-un-email", MDP, "ADMIN")]:
            with self.assertRaises(u.ActionRefusee, msg=args):
                u.creer_utilisateur(self.conn, *args)
        self.assertEqual(len(u.lister_utilisateurs(self.conn)), 2)

    def test_connexion_et_refus(self):
        self.assertEqual(u.se_connecter(self.conn, " ANA@x.MA", MDP).id, self.ana)
        self.assertIsNone(u.se_connecter(self.conn, "ana@x.ma", "faux"))
        self.assertIsNone(u.se_connecter(self.conn, "secret-saisi", MDP))
        u.changer_etat(self.conn, self.admin, self.ana, False)
        self.assertIsNone(u.se_connecter(self.conn, "ana@x.ma", MDP))
        self.assertEqual(self.actions()[:5], ["ECHEC_CONNEXION", "DESACTIVATION",
                                              "ECHEC_CONNEXION", "ECHEC_CONNEXION", "CONNEXION"])
        self.assertNotIn("secret-saisi", str(lire_journal(self.conn)))

    def echouer(self):
        for _ in range(u.MAX_ECHECS):
            self.assertIsNone(u.se_connecter(self.conn, "ana@x.ma", "faux"))

    def test_blocage_puis_reinitialisation(self):
        self.echouer()
        self.assertIsNone(u.se_connecter(self.conn, "ana@x.ma", MDP))
        self.assertEqual(self.actions()[0], "CONNEXION_BLOQUEE")
        self.assertIsNotNone(u.se_connecter(self.conn, "adm@x.ma", MDP))
        u.reinitialiser_mot_de_passe(self.conn, self.admin, self.ana, "nouveau-mdp-22")
        self.assertIsNotNone(u.se_connecter(self.conn, "ana@x.ma", "nouveau-mdp-22"))

    def test_blocage_expire(self):
        with self.conn:
            self.conn.executemany(
                "INSERT INTO journal_activite (date, action, cible_id) "
                "VALUES (datetime('now', ?), 'ECHEC_CONNEXION', ?)",
                [(f"-{u.BLOCAGE + 1} minutes", self.ana)] * u.MAX_ECHECS)
        self.assertIsNotNone(u.se_connecter(self.conn, "ana@x.ma", MDP))

    def test_admin_ne_modifie_pas_son_acces(self):
        for appel in [lambda: u.changer_etat(self.conn, self.admin, self.admin, False),
                      lambda: u.changer_role(self.conn, self.admin, self.admin, "ANALYSTE")]:
            with self.assertRaises(u.ActionRefusee):
                appel()


class TestBase(Base):
    def test_journal_non_modifiable(self):
        for sql in ("UPDATE journal_activite SET details = 'x'", "DELETE FROM journal_activite"):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "journal"):
                self.conn.execute(sql)

    def test_base_version_2_mise_a_jour_sans_perte(self):
        chemin = self.chemin.with_name("v2.db")
        c = sqlite3.connect(chemin)
        c.executescript(SCHEMA.read_text(encoding="utf-8"))
        c.execute("INSERT INTO comptes VALUES ('C1', 'CLIENT')")
        c.commit()
        c.close()
        for _ in range(2):
            c = ouvrir_base(chemin)
            self.assertEqual(c.execute("SELECT numero FROM comptes").fetchall(), [("C1",)])
            self.assertEqual(lire_journal(c), [])
            c.close()

    def test_commande_traiter_demande_le_mot_de_passe(self):
        alerte = self.ajouter_alerte()
        argv = ["moteur.py", "--base", str(self.chemin), "traiter", str(alerte), "CONFIRMEE",
                "--email", "ana@x.ma"]

        def lancer(mot_de_passe):
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch("moteur.getpass.getpass", return_value=mot_de_passe):
                moteur.main()
        with self.assertRaisesRegex(SystemExit, "incorrect"):
            lancer("faux")
        lancer(MDP)
        self.assertEqual(self.actions()[0], "DECISION_ALERTE")


class TestApplication(Base):
    def setUp(self):
        super().setUp()
        self.app = creer_app(self.chemin)

    def navigateur(self, email):
        n = Navigateur(self.app)
        self.assertTrue(n.se_connecter(email, MDP))
        return n

    def test_acces_selon_le_role(self):
        """Chaque page de l'application, pour un visiteur, un analyste et un administrateur."""
        alerte = self.ajouter_alerte()
        attendu = {"/alertes": (302, 200, 403), f"/alertes/{alerte}": (302, 200, 403),
                   "/utilisateurs": (302, 403, 200), "/journal": (302, 403, 200),
                   "/mot-de-passe": (302, 200, 200)}
        qui = [Navigateur(self.app), self.navigateur("ana@x.ma"), self.navigateur("adm@x.ma")]
        for page, codes in attendu.items():
            self.assertEqual(tuple(n.ouvrir(page).status_code for n in qui), codes, page)
        for page, i in [(f"/alertes/{alerte}/decision", 2), ("/utilisateurs", 1),
                        (f"/utilisateurs/{self.admin}/desactiver", 1)]:
            self.assertEqual(qui[i].envoyer(page).status_code, 403, page)
        self.assertEqual(self.actions().count("ACCES_REFUSE"), 7)
        self.assertIn("&lt;b&gt;", qui[1].ouvrir(f"/alertes/{alerte}").get_data(as_text=True))

    def test_formulaire_sans_jeton_refuse(self):
        n = self.navigateur("adm@x.ma")
        for jeton in ({}, {"csrf": "faux"}, {"csrf": "é"}):
            r = n.client.post(f"/utilisateurs/{self.ana}/desactiver", data=jeton)
            self.assertEqual(r.status_code, 400)
        self.assertEqual(Navigateur(self.app).client.post("/connexion").status_code, 400)
        self.assertTrue(u.lire_utilisateur(self.conn, self.ana).actif)

    def test_meme_reponse_pour_tout_refus(self):
        pages = []
        for email in ("ana@x.ma", "inconnu@x.ma"):
            n = Navigateur(self.app)
            r = n.envoyer("/connexion", "/connexion", email=email, mot_de_passe="faux")
            with n.client.session_transaction() as s:
                pages.append((r.status_code, r.get_data(as_text=True).replace(s["csrf"], "")))
        self.assertEqual(pages[0], pages[1])
        self.assertEqual(pages[0][0], 401)

    def test_nouveau_mot_de_passe_ferme_les_autres_sessions(self):
        a, b = self.navigateur("ana@x.ma"), self.navigateur("ana@x.ma")
        a.envoyer("/mot-de-passe", ancien=MDP, nouveau="nouveau-mdp-22",
                  confirmation="nouveau-mdp-22")
        self.assertEqual(a.ouvrir("/alertes").status_code, 200)
        self.assertEqual(b.ouvrir("/alertes").status_code, 302)

    def test_nouveau_role_immediat_et_deconnexion(self):
        n = self.navigateur("ana@x.ma")
        self.navigateur("adm@x.ma").envoyer(f"/utilisateurs/{self.ana}/role", role="ADMIN")
        self.assertEqual(n.ouvrir("/journal?action=CHANGEMENT_ROLE&page=1").status_code, 200)
        n.envoyer("/deconnexion")
        self.assertEqual(n.ouvrir("/journal").status_code, 302)
        self.assertEqual(self.actions()[0], "DECONNEXION")


class TestScenario8(unittest.TestCase):
    def test_deroulement(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            actions = derouler(Path(d) / "t.db")
        self.assertEqual(actions, [
            "CREATION_UTILISATEUR", "CONNEXION", "CREATION_UTILISATEUR", "ECHEC_CONNEXION",
            "CONNEXION", "ACCES_REFUSE", "ACCES_REFUSE", "DECISION_ALERTE", "DESACTIVATION",
            "ECHEC_CONNEXION"])


if __name__ == "__main__":
    unittest.main()
