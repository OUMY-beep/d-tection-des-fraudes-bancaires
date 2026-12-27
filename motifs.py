"""Explique en français pourquoi le modèle signale une transaction."""
import numpy as np
import xgboost
from sklearn.pipeline import Pipeline

from variables import calculer_variables

NOMBRE_MAX = 3
PART_MINIMUM = 0.10  # un motif pèse au moins 10 % de ce qui pousse vers la fraude


def nombre(x):
    return f"{x:,.0f}".replace(",", " ")


def contributions(modele, X):
    """Poids de chaque variable dans la décision (positif : pousse vers la fraude)."""
    if isinstance(modele, Pipeline):  # normalisation puis régression logistique
        return modele[:-1].transform(X) * modele[-1].coef_[0]
    if isinstance(modele, xgboost.XGBClassifier):  # la dernière colonne est la constante
        arbres = (0, modele.best_iteration + 1) if modele.early_stopping_rounds else (0, 0)
        return modele.get_booster().predict(
            xgboost.DMatrix(X), pred_contribs=True, iteration_range=arbres)[:, :-1]
    raise TypeError(f"modèle non pris en charge : {type(modele).__name__}")


def decrire(variable, t):
    """Traduit une variable avec les valeurs de la transaction."""
    vide = t.amount == t.oldbalanceOrg and t.amount > 0
    return {
        "est_transfert": "type d'opération",
        "log_montant": "niveau du montant",
        "log_solde_orig": f"solde de départ de {nombre(t.oldbalanceOrg)}",
        "log_solde_dest": f"solde du destinataire de {nombre(t.oldbalanceDest)}",
        "vide_le_compte": "vide exactement le compte" if vide
                          else "ne vide pas exactement le compte",
        "depasse_le_solde": "dépasse le solde disponible" if t.amount > t.oldbalanceOrg
                            else "ne dépasse pas le solde disponible",
    }[variable]


def parts(modele, noms, transaction):
    """Part de chaque variable dans ce qui pousse vers la fraude : [(description, part)].

    transaction : tableau d'une seule ligne.
    """
    poids = np.asarray(contributions(modele, calculer_variables(transaction)[noms]))[0]
    total = poids[poids > 0].sum()
    t = next(transaction.itertuples())
    return [(decrire(noms[i], t), float(poids[i] / total)) for i in np.argsort(-poids)
            if poids[i] > 0 and poids[i] >= 0.01 * total]


def motiver(modele, noms, transactions):
    """Renvoie, pour chaque transaction, ses principaux motifs, du plus au moins fort."""
    poids = np.asarray(contributions(modele, calculer_variables(transactions)[noms]))
    motifs = []
    for t, p in zip(transactions.itertuples(), poids):
        total = p[p > 0].sum()
        retenus = [i for i in np.argsort(-p)[:NOMBRE_MAX]
                   if p[i] > 0 and p[i] >= PART_MINIMUM * total]
        operation = "virement" if t.type == "TRANSFER" else "retrait"
        motifs.append(f"{operation} de {nombre(t.amount)} : "
                      + ", ".join(decrire(noms[i], t) for i in retenus))
    return motifs
