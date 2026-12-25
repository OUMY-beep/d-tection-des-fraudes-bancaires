"""Variables du modèle, calculées de la même façon à l'entraînement et à l'utilisation.

Seules des informations connues avant l'exécution de la transaction sont utilisées.
Variables écartées volontairement :
- nouveaux soldes : connus seulement après la transaction (fuite d'information) ;
- step / heure : dans PaySim, certaines heures ne contiennent que des fraudes, ce qui
  est un artefact du simulateur ;
- numéros de compte et isFlaggedFraud : identifiants, et résultat d'une autre règle.
"""
import numpy as np
import pandas as pd

TYPES_CONCERNES = ["TRANSFER", "CASH_OUT"]  # les seuls types avec des fraudes
COLONNES = ["type", "amount", "oldbalanceOrg", "oldbalanceDest"]


def est_concernee(df):
    return df["type"].isin(TYPES_CONCERNES)


def calculer_variables(df):
    montant, solde = df["amount"], df["oldbalanceOrg"]
    return pd.DataFrame({
        "est_transfert": (df["type"] == "TRANSFER").astype("int8"),
        "log_montant": np.log1p(montant),
        "log_solde_orig": np.log1p(solde),
        "log_solde_dest": np.log1p(df["oldbalanceDest"]),
        "vide_le_compte": ((montant == solde) & (montant > 0)).astype("int8"),
        "depasse_le_solde": (montant > solde).astype("int8"),
    }, index=df.index)
