"""Crée donnees/demo_paysim.csv : un échantillon de PaySim et des fraudes simulées.

Les scénarios injectés sont artificiels : ce fichier sert à la démonstration,
pas à l'entraînement ni à la mesure des performances du modèle.
"""
from pathlib import Path

import numpy as np
import pandas as pd

GRAINE = 42
N_NORMALES = 4900
N_FRAUDES = 50        # fraudes PaySim, volontairement surreprésentées
N_PAR_SCENARIO = 10
SORTIE = Path("donnees/demo_paysim.csv")


def echantillon_paysim():
    """Lit PaySim par blocs pour limiter la mémoire utilisée."""
    normales, fraudes = [], []
    for i, bloc in enumerate(pd.read_csv("paysim.csv", chunksize=500_000)):
        est_fraude = bloc["isFraud"] == 1
        fraudes.append(bloc[est_fraude])
        normales.append(bloc[~est_fraude].sample(frac=0.002, random_state=GRAINE + i))
    normales = pd.concat(normales).sample(N_NORMALES, random_state=GRAINE)
    fraudes = pd.concat(fraudes).sample(N_FRAUDES, random_state=GRAINE)
    return pd.concat([
        normales.assign(scenario="normal", id_scenario=""),
        fraudes.assign(scenario="fraude_paysim", id_scenario=""),
    ]).sort_index()


class Injecteur:
    """Génère des transactions en tenant à jour le solde des comptes simulés."""

    def __init__(self):
        self.rng = np.random.default_rng(GRAINE)
        self.soldes = {}
        self.lignes = []

    def compte(self, solde=0.0, prefixe="C"):
        # Les numéros PaySim sont < 2 147 483 648 : ceux en 9 milliards sont libres.
        numero = f"{prefixe}{9_000_000_001 + len(self.soldes)}"
        self.soldes[numero] = round(float(solde), 2)
        return numero

    def montant(self, mini, maxi):
        return round(float(self.rng.uniform(mini, maxi)), 2)

    def operation(self, step, type_, montant, orig, dest, scenario, ident, fraude=1):
        avant_o, avant_d = self.soldes[orig], self.soldes[dest]
        assert 0 < montant <= avant_o, "solde insuffisant"
        self.soldes[orig] = round(avant_o - montant, 2)
        if dest.startswith("C"):  # PaySim ne suit pas le solde des marchands
            self.soldes[dest] = round(avant_d + montant, 2)
        self.lignes.append({
            "step": int(step), "type": type_, "amount": montant,
            "nameOrig": orig, "oldbalanceOrg": avant_o, "newbalanceOrig": self.soldes[orig],
            "nameDest": dest, "oldbalanceDest": avant_d, "newbalanceDest": self.soldes[dest],
            "isFraud": fraude, "isFlaggedFraud": 0,
            "scenario": scenario, "id_scenario": ident,
        })

    def compte_vide(self, step, ident):
        """Tout le solde est viré vers un complice, puis retiré."""
        solde = self.montant(50_000, 900_000)
        victime, complice = self.compte(solde), self.compte()
        self.operation(step, "TRANSFER", solde, victime, complice, "compte_vide", ident)
        self.operation(step + 1, "CASH_OUT", solde, complice, self.compte(),
                       "compte_vide", ident)

    def fractionnement(self, step, ident):
        """Virements de moins de 10 000, rapprochés, vers un même compte."""
        victime, complice = self.compte(self.montant(150_000, 500_000)), self.compte()
        for i in range(self.rng.integers(6, 11)):
            self.operation(step + i // 4, "TRANSFER", self.montant(8_000, 9_990),
                           victime, complice, "fractionnement", ident)

    def compte_mule(self, step, ident):
        """Plusieurs victimes alimentent un même compte, vidé juste après."""
        mule = self.compte()
        for i in range(self.rng.integers(5, 9)):
            solde = self.montant(20_000, 200_000)
            montant = round(solde * self.rng.uniform(0.4, 0.9), 2)
            self.operation(step + i // 3, "TRANSFER", montant, self.compte(solde), mule,
                           "compte_mule", ident)
        self.operation(step + 3, "CASH_OUT", self.soldes[mule], mule, self.compte(),
                       "compte_mule", ident)

    def montant_inhabituel(self, step, ident):
        """Petits paiements réguliers (normaux), puis un très gros virement."""
        client = self.compte(self.montant(400_000, 1_000_000))
        for jours in range(6, 0, -1):
            self.operation(step - 24 * jours, "PAYMENT", self.montant(100, 2_000), client,
                           self.compte(prefixe="M"), "historique_normal", ident, fraude=0)
        montant = round(self.soldes[client] * self.rng.uniform(0.5, 0.8), 2)
        self.operation(step, "TRANSFER", montant, client, self.compte(),
                       "montant_inhabituel", ident)

    def circuit(self, step, ident):
        """L'argent passe par 3 à 5 comptes et revient au premier, moins une commission."""
        n = int(self.rng.integers(3, 6))
        depart = self.compte(self.montant(200_000, 600_000))
        comptes = [depart, *(self.compte() for _ in range(n - 1)), depart]
        montant = self.montant(50_000, 150_000)
        for i in range(n):
            self.operation(step + i, "TRANSFER", montant, comptes[i], comptes[i + 1],
                           "circuit", ident)
            montant = round(montant * self.rng.uniform(0.90, 0.98), 2)

    def hausse_activite(self, step, ident):
        """Un paiement par jour (normal), puis une rafale de petits retraits en quelques heures."""
        client = self.compte(self.montant(100_000, 300_000))
        for jours in range(6, 0, -1):
            self.operation(step - 24 * jours, "PAYMENT", self.montant(100, 2_000), client,
                           self.compte(prefixe="M"), "historique_normal", ident, fraude=0)
        for i in range(self.rng.integers(6, 10)):
            self.operation(step + i // 2, "CASH_OUT", self.montant(1_000, 5_000), client,
                           self.compte(), "hausse_activite", ident)

    def nouveaux_partenaires(self, step, ident):
        """Virements réguliers vers deux proches (normaux), puis vers 3 ou 4 inconnus."""
        client = self.compte(self.montant(100_000, 300_000))
        proches = [self.compte(), self.compte()]
        for jours in range(6, 0, -1):
            self.operation(step - 24 * jours, "TRANSFER", self.montant(500, 3_000), client,
                           proches[jours % 2], "historique_normal", ident, fraude=0)
        for i in range(self.rng.integers(3, 5)):
            self.operation(step + 2 * i, "TRANSFER", self.montant(4_000, 9_000), client,
                           self.compte(), "nouveaux_partenaires", ident)

    def generer(self):
        # Ajouter tout nouveau scénario à la fin : les précédents restent identiques.
        for nom in ["compte_vide", "fractionnement", "compte_mule", "montant_inhabituel",
                    "circuit", "hausse_activite", "nouveaux_partenaires"]:
            for i in range(1, N_PAR_SCENARIO + 1):
                # 6 jours d'historique avant, quelques heures de marge après (max 743)
                getattr(self, nom)(self.rng.integers(150, 738), f"{nom}_{i:02d}")
        return pd.DataFrame(self.lignes)


def main(sortie=SORTIE):
    demo = pd.concat([echantillon_paysim(), Injecteur().generer()], ignore_index=True)
    demo = demo.sort_values("step", kind="stable")  # garde l'ordre des opérations
    sortie = Path(sortie)
    sortie.parent.mkdir(exist_ok=True)
    demo.to_csv(sortie, index=False, lineterminator="\n")
    print(f"{len(demo)} lignes enregistrées dans {sortie}")
    print(demo.groupby("scenario")["isFraud"].agg(lignes="size", fraudes="sum"))


if __name__ == "__main__":
    main()
