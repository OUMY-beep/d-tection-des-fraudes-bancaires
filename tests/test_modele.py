"""Tests des variables, du découpage et du modèle sauvegardé."""
import json
import sys
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
from entrainer_modeles import choisir_seuil, decouper, mesurer
from variables import calculer_variables


class TestPreparation(unittest.TestCase):
    def test_variables(self):
        df = pd.DataFrame({"type": ["TRANSFER", "CASH_OUT", "CASH_OUT"],
                           "amount": [100.0, 50.0, 0.0], "oldbalanceOrg": [100.0, 20.0, 0.0],
                           "oldbalanceDest": [0.0, 5.0, 0.0]})
        v = calculer_variables(df)
        self.assertEqual(v["est_transfert"].tolist(), [1, 0, 0])
        self.assertEqual(v["vide_le_compte"].tolist(), [1, 0, 0])
        self.assertEqual(v["depasse_le_solde"].tolist(), [0, 1, 0])
        self.assertTrue(np.isfinite(v.to_numpy()).all())

    def test_decoupage_chronologique(self):
        steps = np.random.default_rng(0).integers(1, 100, 5000)
        jeux = decouper(pd.DataFrame({"step": steps}))
        self.assertLess(jeux["train"]["step"].max(), jeux["validation"]["step"].min())
        self.assertLess(jeux["validation"]["step"].max(), jeux["test"]["step"].min())
        self.assertEqual(sum(map(len, jeux.values())), 5000)

    def test_seuil_et_mesures(self):
        y, proba = np.array([0, 0, 1, 1]), np.array([0.1, 0.2, 0.7, 0.9])
        seuil = choisir_seuil(y, proba)
        self.assertEqual(seuil, 0.7)
        self.assertEqual(mesurer(y, proba >= seuil, proba)["f1"], 1.0)
        m = mesurer(y, np.array([1, 0, 1, 0]))
        self.assertEqual((m["precision"], m["rappel"]), (0.5, 0.5))


class TestModeleSauvegarde(unittest.TestCase):
    def test_recharge_et_retrouve_les_metriques(self):
        m = joblib.load(RACINE / "modeles" / "modele_fraude.joblib")
        metriques = json.loads((RACINE / "modeles" / "metriques.json").read_text("utf-8"))
        self.assertEqual((m["nom"], m["date"]), (metriques["modele_retenu"], metriques["date"]))
        demo = pd.read_csv(RACINE / "donnees" / "demo_paysim.csv")
        fraudes = demo[demo["id_scenario"].notna() & (demo["isFraud"] == 1)]
        X = calculer_variables(fraudes)
        self.assertEqual(list(X.columns), m["variables"])
        alerte = m["modele"].predict_proba(X)[:, 1] >= m["seuil"]
        attendu = metriques["modeles"][m["nom"]]["scenarios_injectes"]
        # Seuls les scénarios qui existaient à l'entraînement ont une mesure enregistrée.
        for nom, groupe in pd.Series(alerte).groupby(fraudes["scenario"].to_numpy()):
            if nom in attendu:
                self.assertEqual(int(groupe.sum()), attendu[nom]["detectees"], nom)


if __name__ == "__main__":
    unittest.main()
