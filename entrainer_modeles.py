"""Entraîne deux modèles sur PaySim, les compare et sauvegarde le meilleur.

Usage : python entrainer_modeles.py

Découpage chronologique (70 / 15 / 15 %) : on apprend sur le passé, on règle sur la
validation, et on mesure une seule fois sur la période la plus récente.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, confusion_matrix, precision_recall_curve
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from variables import COLONNES, calculer_variables, est_concernee

GRAINE = 42
DOSSIER = Path("modeles")
DEMO = Path("donnees/demo_paysim.csv")


def charger():
    df = pd.read_csv("paysim.csv", usecols=["step", "isFraud", *COLONNES],
                     dtype={"step": "int16", "type": "category", "isFraud": "int8"})
    return df[est_concernee(df)]


def decouper(df, parts=(0.70, 0.85)):
    """Coupe par ordre de step, sans jamais partager une même heure entre deux jeux."""
    cumul = df["step"].value_counts().sort_index().cumsum() / len(df)
    fin_train, fin_val = (cumul.index[cumul >= p][0] for p in parts)
    return {
        "train": df[df["step"] <= fin_train],
        "validation": df[(df["step"] > fin_train) & (df["step"] <= fin_val)],
        "test": df[df["step"] > fin_val],
    }


def choisir_seuil(y, proba):
    """Seuil qui maximise le F1 (à appeler sur la validation uniquement)."""
    p, r, seuils = precision_recall_curve(y, proba)
    f1 = 2 * p * r / np.maximum(p + r, 1e-12)
    return float(seuils[f1[:-1].argmax()])


def mesurer(y, alerte, proba=None):
    vn, fp, fn, vp = confusion_matrix(y, alerte, labels=[0, 1]).ravel().tolist()
    m = {
        "precision": vp / (vp + fp) if vp + fp else 0.0,
        "rappel": vp / (vp + fn) if vp + fn else 0.0,
        "f1": 2 * vp / (2 * vp + fp + fn) if vp else 0.0,
        "vrais_positifs": vp, "faux_positifs": fp, "faux_negatifs": fn, "vrais_negatifs": vn,
    }
    if proba is not None:
        m["auc_pr"] = float(average_precision_score(y, proba))
    return m


def entrainer_logistique(X, y, X_val, y_val):
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)).fit(X, y)


def entrainer_xgboost(X, y, X_val, y_val):
    modele = XGBClassifier(
        n_estimators=400, learning_rate=0.1, max_depth=5, min_child_weight=5,
        subsample=0.8, colsample_bytree=0.8, eval_metric="aucpr",
        early_stopping_rounds=30, tree_method="hist", n_jobs=4, random_state=GRAINE,
    )
    return modele.fit(X, y, eval_set=[(X_val, y_val)], verbose=False)


def rappel_par_scenario(modele, seuil):
    """Part des fraudes injectées détectées. Les lignes PaySim du CSV sont exclues :
    certaines ont servi à l'entraînement."""
    demo = pd.read_csv(DEMO)
    fraudes = demo[demo["id_scenario"].notna() & (demo["isFraud"] == 1)]
    alerte = modele.predict_proba(calculer_variables(fraudes))[:, 1] >= seuil
    detail = pd.DataFrame({"scenario": fraudes["scenario"], "alerte": alerte})
    return {nom: {"fraudes": len(g), "detectees": int(g.sum())}
            for nom, g in detail.groupby("scenario")["alerte"]}


def tracer(rappels, scenarios):
    """Rappel sur le test, puis part des fraudes injectées détectées."""
    plt.rcParams.update({"text.color": "#191919", "ytick.color": "#666666"})
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    parts = {s: d["detectees"] / d["fraudes"] for s, d in scenarios.items()}
    for ax, titre, valeurs, couleur in [
        (axes[0], "Rappel sur la période de test", rappels, "#257de0"),
        (axes[1], "Fraudes injectées détectées", parts, "#f47230"),
    ]:
        pct = [v * 100 for v in valeurs.values()]
        b = ax.barh(list(valeurs), pct, height=0.45, color=couleur)
        ax.bar_label(b, [f"{v:.1f} %".replace(".", ",") for v in pct], padding=5)
        ax.set_xlim(0, 118)
        ax.invert_yaxis()
        ax.xaxis.set_visible(False)
        ax.spines[["top", "right", "bottom"]].set_visible(False)
        ax.spines["left"].set_color("#e6e6e6")
        ax.tick_params(axis="y", length=0)
        ax.set_title(titre, loc="left", fontsize=11)
    fig.suptitle("Très bons sur PaySim, les modèles ne voient que les comptes vidés",
                 x=0.01, ha="left", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig("graphiques/06_resultats_modeles.png", dpi=160)
    plt.close(fig)


def main():
    jeux = decouper(charger())
    X = {n: calculer_variables(d) for n, d in jeux.items()}
    y = {n: d["isFraud"] for n, d in jeux.items()}
    decoupage = {n: {"steps": [int(d["step"].min()), int(d["step"].max())],
                     "transactions": len(d), "fraudes": int(d["isFraud"].sum()),
                     "taux_fraude": float(d["isFraud"].mean())} for n, d in jeux.items()}
    for nom, d in decoupage.items():
        print(f"{nom:<11} steps {d['steps'][0]:>3}-{d['steps'][1]:<3} {d['transactions']:>9} "
              f"transactions, {d['fraudes']} fraudes ({d['taux_fraude']:.2%})")

    modeles, resultats = {}, {}
    for nom, entrainer in [("Régression logistique", entrainer_logistique),
                           ("XGBoost", entrainer_xgboost)]:
        modele = entrainer(X["train"], y["train"], X["validation"], y["validation"])
        proba = {j: modele.predict_proba(X[j])[:, 1] for j in ("validation", "test")}
        seuil = choisir_seuil(y["validation"], proba["validation"])
        modeles[nom] = modele
        resultats[nom] = {
            "seuil": seuil,
            **{j: mesurer(y[j], p >= seuil, p) for j, p in proba.items()},
            "scenarios_injectes": rappel_par_scenario(modele, seuil),
        }
    regle = mesurer(y["test"], X["test"]["vide_le_compte"])

    # Contrôle : que vaut XGBoost sans rien savoir du solde de l'émetteur ?
    sans = ["est_transfert", "log_montant", "log_solde_dest"]
    m = entrainer_xgboost(X["train"][sans], y["train"], X["validation"][sans], y["validation"])
    s = choisir_seuil(y["validation"], m.predict_proba(X["validation"][sans])[:, 1])
    p = m.predict_proba(X["test"][sans])[:, 1]
    sans_solde = mesurer(y["test"], p >= s, p)

    # Le choix se fait sur la validation : le test ne sert qu'à la mesure finale.
    # À égalité (4 décimales), max garde le premier de la liste, donc le plus simple.
    meilleur = max(resultats, key=lambda n: round(resultats[n]["validation"]["auc_pr"], 4))

    print(f"\n{'Test':<30}{'précision':>10}{'rappel':>9}{'F1':>8}{'AUC-PR':>8}{'FP':>7}{'FN':>6}")
    lignes = [("Règle montant = solde", regle), *((n, r["test"]) for n, r in resultats.items()),
              ("XGBoost sans solde émetteur", sans_solde)]
    for nom, r in lignes:
        auc = f"{r['auc_pr']:.3f}" if "auc_pr" in r else "-"
        print(f"{nom:<30}{r['precision']:>10.1%}{r['rappel']:>9.1%}{r['f1']:>8.3f}{auc:>8}"
              f"{r['faux_positifs']:>7}{r['faux_negatifs']:>6}")
    print("\nFraudes injectées détectées")
    for nom, r in resultats.items():
        print(f"  {nom} : " + ", ".join(f"{s} {d['detectees']}/{d['fraudes']}"
                                       for s, d in r["scenarios_injectes"].items()))

    DOSSIER.mkdir(exist_ok=True)
    date = datetime.now(timezone.utc).isoformat(timespec="seconds")
    joblib.dump({"nom": meilleur, "modele": modeles[meilleur], "date": date,
                 "seuil": resultats[meilleur]["seuil"], "variables": list(X["train"].columns)},
                DOSSIER / "modele_fraude.joblib")
    (DOSSIER / "metriques.json").write_text(json.dumps({
        "date": date, "modele_retenu": meilleur, "decoupage": decoupage, "modeles": resultats,
        "regle_montant_egal_solde": {"test": regle},
        "xgboost_sans_solde_emetteur": {"test": sans_solde},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tracer({nom: r["rappel"] for nom, r in lignes},
           resultats[meilleur]["scenarios_injectes"])
    print(f"\nModèle retenu : {meilleur} -> {DOSSIER / 'modele_fraude.joblib'}")


if __name__ == "__main__":
    main()
