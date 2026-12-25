"""Produit les graphiques d'exploration de PaySim dans le dossier graphiques/."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter

DOSSIER = Path("graphiques")
NORMAL, FRAUDE = "#257de0", "#f47230"
ENCRE, ENCRE_2, GRILLE = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.family": "sans-serif", "font.size": 10, "text.color": ENCRE,
    "axes.edgecolor": GRILLE, "axes.labelcolor": ENCRE_2, "axes.axisbelow": True,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.titlelocation": "left", "axes.titlesize": 11,
    "xtick.color": ENCRE_2, "ytick.color": ENCRE_2, "grid.color": GRILLE,
    "figure.facecolor": "white", "savefig.dpi": 160,
})


def entier(x):
    return f"{x:,.0f}".replace(",", " ")


def pourcent(x, decimales=2):
    return f"{x:.{decimales}f} %".replace(".", ",")


def compact(x, _=None):
    if x >= 1e6:
        return f"{x / 1e6:g} M".replace(".", ",")
    return f"{x / 1e3:g} k".replace(".", ",") if x >= 1e3 else f"{x:g}"


def enregistrer(fig, nom, titre):
    fig.suptitle(titre, x=0.01, ha="left", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(DOSSIER / nom)
    plt.close(fig)
    print("Enregistré :", DOSSIER / nom)


def barres(ax, noms, valeurs, format_valeur, couleurs):
    b = ax.barh(noms, valeurs, height=0.45, color=couleurs)
    ax.bar_label(b, [format_valeur(v) for v in valeurs], padding=5, color=ENCRE)
    ax.set_xlim(0, max(valeurs) * 1.22)
    ax.xaxis.set_visible(False)
    ax.spines["bottom"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.invert_yaxis()


def main():
    DOSSIER.mkdir(exist_ok=True)
    df = pd.read_csv(
        "paysim.csv",
        usecols=["step", "type", "amount", "oldbalanceOrg", "isFraud"],
        dtype={"step": "int16", "type": "category", "isFraud": "int8"},
    )
    taux = df["isFraud"].mean() * 100

    # 1. Déséquilibre des classes
    n = df["isFraud"].value_counts()
    fig, ax = plt.subplots(figsize=(8, 2.6))
    barres(ax, ["Normales", "Frauduleuses"], [n[0], n[1]], entier, [NORMAL, FRAUDE])
    enregistrer(fig, "01_desequilibre_classes.png",
                f"Les fraudes ne représentent que {pourcent(taux)} des transactions")

    # 2. Volume et taux de fraude par type
    par_type = df.groupby("type", observed=True)["isFraud"].agg(["size", "mean"])
    par_type = par_type.sort_values("size", ascending=False)
    fig, (a, b) = plt.subplots(1, 2, figsize=(10, 3.6))
    barres(a, par_type.index.tolist(), par_type["size"].tolist(), entier, NORMAL)
    a.set_title("Nombre de transactions")
    barres(b, par_type.index.tolist(), (par_type["mean"] * 100).tolist(), pourcent, FRAUDE)
    b.set_title("Taux de fraude")
    enregistrer(fig, "02_fraude_par_type.png",
                "La fraude n'existe que dans TRANSFER et CASH_OUT")

    # 3. Montants, sur les deux types concernés (échelle log : montants nuls exclus)
    cible = df[df["type"].isin(["TRANSFER", "CASH_OUT"])]
    bornes = np.logspace(1, 8, 57)
    fig, ax = plt.subplots(figsize=(9, 4.2))
    for classe, nom, couleur in [(0, "Normales", NORMAL), (1, "Frauduleuses", FRAUDE)]:
        m = cible.loc[(cible["isFraud"] == classe) & (cible["amount"] > 0), "amount"]
        h = np.histogram(m, bornes)[0] / len(m) * 100
        ax.stairs(h, bornes, color=couleur, linewidth=2,
                  label=f"{nom} (médiane {entier(m.median())})")
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(FuncFormatter(compact))
    ax.set_xlabel("Montant (échelle logarithmique)")
    ax.set_ylabel("% des transactions de la classe")
    ax.grid(axis="y")
    ax.legend(frameon=False, loc="upper left")
    enregistrer(fig, "03_distribution_montants.png",
                "Les montants frauduleux sont plus élevés (TRANSFER et CASH_OUT)")

    # 4. Profil horaire
    heure = df.groupby(df["step"] % 24)["isFraud"].agg(["size", "sum"])
    heure["taux"] = heure["sum"] / heure["size"] * 100
    fig, axes = plt.subplots(3, 1, figsize=(9, 7), sharex=True)
    for ax, colonne, titre, couleur in [
        (axes[0], "size", "Nombre de transactions", NORMAL),
        (axes[1], "sum", "Nombre de fraudes", FRAUDE),
        (axes[2], "taux", "Taux de fraude (%)", FRAUDE),
    ]:
        ax.bar(heure.index, heure[colonne], width=0.6, color=couleur)
        ax.set_title(titre)
        ax.grid(axis="y")
        ax.yaxis.set_major_formatter(FuncFormatter(compact))
    axes[2].set_xticks(range(0, 24, 2))
    axes[2].set_xlabel("Heure simulée (step modulo 24)")
    enregistrer(fig, "04_profil_horaire.png",
                "Le nombre de fraudes reste stable quand l'activité normale chute")

    # 5. Compte vidé : montant exactement égal au solde de départ
    vide = (cible["amount"] == cible["oldbalanceOrg"]) & (cible["oldbalanceOrg"] > 0)
    part = vide.groupby(cible["isFraud"]).mean() * 100
    fig, ax = plt.subplots(figsize=(8, 2.8))
    barres(ax, ["Normales", "Frauduleuses"], [part[0], part[1]],
           lambda v: pourcent(v, 1), [NORMAL, FRAUDE])
    ax.set_title("Part des TRANSFER et CASH_OUT dont le montant égale le solde du compte")
    enregistrer(fig, "05_comptes_vides.png",
                "Presque toutes les fraudes vident exactement le compte")


if __name__ == "__main__":
    main()
