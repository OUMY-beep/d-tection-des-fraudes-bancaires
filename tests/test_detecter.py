"""Tests du script unique et des motifs du modèle."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
from importer_csv import ouvrir_base
from moteur import lister_alertes
from motifs import contributions, motiver
from scenario1 import DEMO
from variables import calculer_variables


class TestScriptUnique(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "t.db"

    def lancer(self, fichier):
        return subprocess.run(
            [sys.executable, "-X", "utf8", RACINE / "detecter.py", fichier, "--base", self.base],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "SMTP_HOTE": ""})  # jamais de vrai email

    def test_du_csv_aux_alertes_motivees(self):
        r = self.lancer(DEMO)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("119 créées", r.stdout)
        r = self.lancer(DEMO)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("déjà importé", r.stdout)
        self.assertIn("0 créées", r.stdout)
        conn = ouvrir_base(self.base)
        alertes = lister_alertes(conn)
        conn.close()
        self.assertEqual(len(alertes), 119)
        for a in alertes:
            motif = a[6].removeprefix("modèle : ")
            self.assertGreater(len(motif), 10, a)

    def test_fichier_refuse(self):
        mauvais = self.base.with_name("mauvais.csv")
        mauvais.write_text("a,b\n1,2\n", encoding="utf-8")
        r = self.lancer(mauvais)
        self.assertEqual(r.returncode, 1)
        self.assertIn("colonnes manquantes", r.stderr)


class TestMotifs(unittest.TestCase):
    def test_contributions_fideles_au_modele(self):
        """Leur somme, à une constante près, doit redonner le score interne du modèle."""
        rng = np.random.default_rng(0)
        solde = rng.uniform(1e3, 1e5, 400)
        vide = rng.random(400) < 0.3
        df = pd.DataFrame({"type": rng.choice(["TRANSFER", "CASH_OUT"], 400),
                           "amount": np.where(vide, solde, solde * rng.uniform(0.1, 2, 400)),
                           "oldbalanceOrg": solde, "oldbalanceDest": rng.uniform(0, 1e5, 400)})
        X, y = calculer_variables(df), vide.astype(int)
        xgb = XGBClassifier(n_estimators=40, max_depth=3, early_stopping_rounds=3)
        for modele in (make_pipeline(StandardScaler(), LogisticRegression()).fit(X, y),
                       xgb.fit(X, y, eval_set=[(X[:100], y[:100])], verbose=False)):
            p = modele.predict_proba(X)[:, 1].astype(float)
            ecart = np.log(p / (1 - p)) - np.asarray(contributions(modele, X)).sum(axis=1)
            self.assertLess(np.ptp(ecart), 1e-2)
            cas = df[vide].head(5)
            for motif in motiver(modele, list(X.columns), cas):
                self.assertIn("vide exactement le compte", motif)


if __name__ == "__main__":
    unittest.main()
