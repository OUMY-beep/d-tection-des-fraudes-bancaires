"""Test de la démonstration complète, sans Internet."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from demonstration import preparer, repeter
from importer_csv import ouvrir_base
from scenario6 import modele_simule
from utilisateurs import lister_utilisateurs


class TestDemonstration(unittest.TestCase):
    def test_chaine_complete(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as s:
            repeter(d, modele_simule)
        self.assertIn("Fin", s.getvalue())

    def test_preparation_sans_ecrasement(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            chemin = Path(d) / "demo.db"
            preparer(chemin)
            conn = ouvrir_base(chemin)
            self.assertEqual(len(lister_utilisateurs(conn)), 2)
            conn.close()
            with self.assertRaises(SystemExit):
                preparer(chemin)


if __name__ == "__main__":
    unittest.main()
