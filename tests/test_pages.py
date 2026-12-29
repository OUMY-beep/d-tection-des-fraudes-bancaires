"""Tests des pages : tableau de bord, transactions, import, alertes et administration."""
import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as application
from importer_csv import enregistrer, ouvrir_base
from journal import lire_journal
from scenario8 import Navigateur
from scenarios_5_et_7 import derouler
from tableau_de_bord import resumer
from transactions import SaisieInvalide, lire_transaction, lister_transactions, soumettre
from utilisateurs import creer_utilisateur

MDP = "mot-de-passe-1"
ENTETE = "step,type,amount,nameOrig,oldbalanceOrg,newbalanceOrig,nameDest,oldbalanceDest,newbalanceDest\n"
SAISIE = {"step": "5", "type": "TRANSFER", "amount": "100", "nameOrig": "c1",
          "oldbalanceOrg": "1 000,50", "nameDest": "C2", "oldbalanceDest": "20"}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.conn = ouvrir_base(self.dossier / "t.db")
        self.addCleanup(self.conn.close)
        self.admin = creer_utilisateur(self.conn, "Adm", "adm@x.ma", MDP, "ADMIN")
        self.ana = creer_utilisateur(self.conn, "Ana", "ana@x.ma", MDP, "ANALYSTE")
        self.app = application.creer_app(self.dossier / "t.db", self.dossier / "rejets")

    def navigateur(self, email="ana@x.ma"):
        n = Navigateur(self.app)
        self.assertTrue(n.se_connecter(email, MDP))
        return n


class TestTransactions(Base):
    def test_soldes_calcules(self):
        t = lire_transaction(self.conn, soumettre(self.conn, self.ana, SAISIE))
        self.assertEqual((t["compte_orig"], t["nouveau_solde_orig"], t["nouveau_solde_dest"]),
                         ("C1", 900.5, 120))
        self.assertIsNotNone(t["probabilite"])
        t = lire_transaction(self.conn, soumettre(self.conn, self.ana,
                                                  {**SAISIE, "type": "CASH_IN"}))
        self.assertEqual((t["nouveau_solde_orig"], t["nouveau_solde_dest"]), (1100.5, 0))
        self.assertIsNone(t["probabilite"])

    def test_soldes_de_chaque_type(self):
        # Sens observé dans PaySim : seul CASH_IN crédite l'émetteur ; le marchand reste à 0.
        attendus = {"CASH_IN": ("C2", 1100.5, 0), "CASH_OUT": ("C2", 900.5, 120),
                    "DEBIT": ("C2", 900.5, 120), "TRANSFER": ("C2", 900.5, 120),
                    "PAYMENT": ("M2", 900.5, 20)}
        for type_, (dest, orig_apres, dest_apres) in attendus.items():
            with self.subTest(type_):
                t = lire_transaction(self.conn, soumettre(
                    self.conn, self.ana, {**SAISIE, "type": type_, "nameDest": dest}))
                self.assertEqual((t["ancien_solde_orig"], t["nouveau_solde_orig"],
                                  t["ancien_solde_dest"], t["nouveau_solde_dest"]),
                                 (1000.5, orig_apres, 20, dest_apres))

    def test_saisies_refusees(self):
        for champ, valeur in [("amount", "-1"), ("amount", "nan"), ("step", "0"), ("type", "X"),
                              ("nameDest", "C1"), ("nameOrig", ""), ("oldbalanceDest", "")]:
            with self.assertRaises(SaisieInvalide, msg=(champ, valeur)):
                soumettre(self.conn, self.ana, {**SAISIE, champ: valeur})
        self.assertEqual(lister_transactions(self.conn), [])

    def test_filtres_et_pages(self):
        with self.conn:
            enregistrer(self.conn, None, [
                (1, "PAYMENT", i, "C1", 0, 0, f"M{i}", 0, 0, None, 0) for i in range(1, 61)])
            enregistrer(self.conn, None, [(1, "TRANSFER", 5, "C8", 9, 4, "C1", 0, 5, None, 0)])
        self.assertEqual(len(lister_transactions(self.conn, compte="C1", limite=100)), 61)
        self.assertEqual(len(lister_transactions(self.conn, "TRANSFER", "C1")), 1)
        self.assertEqual(lister_transactions(self.conn, signalees=True), [])
        n = self.navigateur()
        page1 = n.ouvrir("/transactions?type=PAYMENT").get_data(as_text=True)
        lien = re.search(r'href="([^"]+)">Page suivante', page1)[1].replace("&amp;", "&")
        page2 = n.ouvrir(lien).get_data(as_text=True)
        self.assertEqual(page2.count('href="/transactions/') - 2, 10)  # 2 liens d'action
        self.assertNotIn("Page suivante", page2)


class TestImport(Base):
    def envoyer(self, contenu, nom="essai.csv"):
        return self.navigateur().envoyer("/transactions/import",
                                         fichier=(io.BytesIO(contenu.encode()), nom))

    def test_rejets_telechargeables_puis_double_import(self):
        contenu = ENTETE + "1,TRANSFER,10,C1,10,0,C2,0,10\n1,TRANSFER,-1,C1,10,0,C2,0,10\n"
        r = self.envoyer(contenu, "../../essai.csv")
        self.assertIn("1 lignes enregistrées, 1 rejetées", r.get_data(as_text=True))
        rapport = self.navigateur().ouvrir("/imports/1/rejets")
        self.assertIn("amount : nombre", rapport.get_data(as_text=True))
        rapport.close()
        self.assertEqual(len(list((self.dossier / "rejets").iterdir())), 1)
        self.assertIn("déjà importé", self.envoyer(contenu).get_data(as_text=True))
        self.assertEqual(len(lire_journal(self.conn, "IMPORT_CSV")), 1)

    def test_fichiers_refuses(self):
        for contenu, nom in [("a,b\n1,2\n", "x.csv"), ("", "x.csv"), ("a", "")]:
            self.assertEqual(self.envoyer(contenu, nom).status_code, 400)
        self.assertEqual(self.navigateur().ouvrir("/imports/9/rejets").status_code, 404)

    def test_taille_limitee(self):
        gros = b"x" * (application.TAILLE_CSV * 1024 * 1024 + 1)
        n = self.navigateur()
        self.assertEqual(n.envoyer("/transactions/import",
                                   fichier=(io.BytesIO(gros), "g.csv")).status_code, 413)
        # Les autres formulaires, et l'administrateur, gardent une limite basse.
        petit = b"x" * 100_000
        n = self.navigateur("adm@x.ma")
        self.assertEqual(n.envoyer("/transactions/import",
                                   fichier=(io.BytesIO(petit), "p.csv")).status_code, 413)


class TestTableauEtRoles(Base):
    def test_acces_selon_le_role(self):
        soumettre(self.conn, self.ana, SAISIE)
        attendu = {"/": (302, 200, 200), "/transactions": (302, 200, 403),
                   "/transactions/1": (302, 200, 403), "/comptes/C1": (302, 200, 403),
                   "/comptes/C404": (302, 404, 403), "/transactions/nouvelle": (302, 200, 403),
                   "/transactions/import": (302, 200, 403), "/imports/1/rejets": (302, 404, 403),
                   "/administration": (302, 403, 200)}
        qui = [Navigateur(self.app), self.navigateur(), self.navigateur("adm@x.ma")]
        for page, codes in attendu.items():
            self.assertEqual(tuple(n.ouvrir(page).status_code for n in qui), codes, page)

    def test_resume(self):
        self.assertEqual(resumer(self.conn)["jours"], [])
        with self.conn:
            self.conn.execute("INSERT INTO comptes VALUES ('C1', 'CLIENT')")
            self.conn.executemany("INSERT INTO alertes (type, compte, step, score, explication) "
                                  "VALUES (?, 'C1', ?, 50, 'x')",
                                  [("circuit", 24), ("circuit", 25), ("modele", 999_999_999)])
        r = resumer(self.conn)
        self.assertEqual(r["types"], [("circuit", 2, 2), ("modele", 1, 1)])
        self.assertEqual((len(r["jours"]), r["jours"][-1][1]), (31, 1))  # figure bornée
        analyste, admin = (self.navigateur(e).ouvrir("/").get_data(as_text=True)
                           for e in ("ana@x.ma", "adm@x.ma"))
        self.assertIn("À traiter en premier", analyste)
        self.assertNotIn("/alertes", admin)


class TestScenarios(unittest.TestCase):
    def test_deroulement(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as s:
            derouler(d)
        self.assertEqual(s.getvalue().count("  OK  "), 12)


if __name__ == "__main__":
    unittest.main()
