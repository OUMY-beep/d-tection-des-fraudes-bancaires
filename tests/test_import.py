"""Tests de l'import et du scénario 1 : python -m unittest discover tests"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from importer_csv import OBLIGATOIRES, ImportRefuse, importer, ouvrir_base
from scenario1 import DEMO, comptes_vides

COLONNES = [*OBLIGATOIRES, "isFraud", "isFlaggedFraud"]
VALIDE = dict(zip(COLONNES, ["1", "TRANSFER", "100.5", "C1", "100.5", "0", "C2", "0",
                             "100.5", "1", "0"]))


class TestImport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.conn = ouvrir_base(":memory:")
        self.addCleanup(self.conn.close)

    def ecrire(self, lignes, colonnes=COLONNES, nom="t.csv"):
        chemin = self.dossier / nom
        with chemin.open("w", encoding="utf-8", newline="") as f:
            e = csv.DictWriter(f, colonnes, extrasaction="ignore")
            e.writeheader()
            e.writerows(lignes)
        return chemin

    def importer(self, chemin):
        return importer(self.conn, chemin, self.dossier / "rejets")

    def compter(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def refuse(self, chemin, motif):
        with self.assertRaisesRegex(ImportRefuse, motif):
            self.importer(chemin)

    def test_ligne_valide(self):
        r = self.importer(self.ecrire([VALIDE, {**VALIDE, "nameDest": "M3"}]))
        self.assertEqual((r.valides, r.rejetees, r.rapport), (2, 0, None))
        self.assertEqual(self.compter("comptes"), 3)
        ligne = self.conn.execute(
            "SELECT step, type, montant, compte_orig, fraude_reelle FROM transactions").fetchone()
        self.assertEqual(ligne, (1, "TRANSFER", 100.5, "C1", 1))

    def test_etiquette_facultative(self):
        self.importer(self.ecrire([VALIDE], OBLIGATOIRES))
        self.assertIsNone(
            self.conn.execute("SELECT fraude_reelle FROM transactions").fetchone()[0])

    def test_valeurs_invalides(self):
        cas = {
            "step": ["0", "-1", "1.5", "abc", ""], "type": ["ACHAT", ""],
            "amount": ["-1", "nan", "inf", "abc", ""], "oldbalanceOrg": ["-5", "x"],
            "nameOrig": ["X1", "C", "", "C2"], "isFraud": ["2", "oui"],
        }
        lignes = [{**VALIDE, c: v} for c, valeurs in cas.items() for v in valeurs]
        r = self.importer(self.ecrire([VALIDE, *lignes]))
        self.assertEqual((r.valides, r.rejetees), (1, len(lignes)))
        with r.rapport.open(encoding="utf-8", newline="") as f:
            rapport = list(csv.DictReader(f))
        self.assertEqual(rapport[0]["ligne"], "3")
        self.assertIn("step", rapport[0]["raisons"])

    def test_nombre_de_colonnes(self):
        chemin = self.ecrire([VALIDE])
        with chemin.open("a", encoding="utf-8") as f:
            f.write("1,TRANSFER,5\n" + ",".join(VALIDE.values()) + ",en trop\n")
        r = self.importer(chemin)
        self.assertEqual((r.valides, r.rejetees), (1, 2))

    def test_rapport_corrige_reimportable(self):
        r = self.importer(self.ecrire([VALIDE, {**VALIDE, "type": "ACHAT"}]))
        corrige = self.dossier / "corrige.csv"
        corrige.write_text(r.rapport.read_text(encoding="utf-8").replace("ACHAT", "PAYMENT"),
                           encoding="utf-8")
        self.assertEqual(self.importer(corrige).valides, 1)
        self.assertEqual(self.compter("transactions"), 2)

    def test_fichiers_refuses_sans_rien_enregistrer(self):
        self.refuse(self.ecrire([VALIDE], [c for c in COLONNES if c != "amount"]), "amount")
        self.refuse(self.ecrire([{**VALIDE, "type": "X"}]), "aucune ligne valide")
        self.refuse(self.ecrire([]), "aucune ligne valide")
        vide = self.dossier / "vide.csv"
        vide.write_bytes(b"")
        self.refuse(vide, "vide")
        latin = self.dossier / "latin.csv"
        latin.write_bytes(self.ecrire([VALIDE]).read_bytes() + b"\xe9\n")
        self.refuse(latin, "UTF-8")
        for table in ("imports", "comptes", "transactions"):
            self.assertEqual(self.compter(table), 0, table)

    def test_double_import(self):
        self.importer(self.ecrire([VALIDE]))
        self.refuse(self.ecrire([VALIDE], nom="copie.csv"), "déjà importé")
        self.assertEqual(self.compter("transactions"), 1)


class TestScenario1(unittest.TestCase):
    def test_compte_vide_de_bout_en_bout(self):
        with DEMO.open(encoding="utf-8", newline="") as f:
            lignes = list(csv.DictReader(f))
        attendus = {x["nameOrig"] for x in lignes
                    if x["scenario"] == "compte_vide" and x["type"] == "TRANSFER"}
        conn = ouvrir_base(":memory:")
        self.addCleanup(conn.close)
        r = importer(conn, DEMO)
        self.assertEqual((r.valides, r.rejetees), (len(lignes), 0))
        trouves = [cas[3] for cas in comptes_vides(conn)]
        self.assertEqual(len(attendus), 10)
        self.assertCountEqual(trouves, attendus)


if __name__ == "__main__":
    unittest.main()
