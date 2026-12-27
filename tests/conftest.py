"""Écrit le tableau de tests à partir des résultats réels : pytest --tableau."""
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pytest

FICHIER = Path(__file__).with_name("tableau_de_tests.md")
EXIGENCES = {   # cahier des charges, §10.2, dans l'ordre
    1: "Importer et consulter un fichier de transactions valide ; détecter un fichier incorrect",
    2: "Lancer la détection et consulter un score ou un indicateur de risque",
    3: "Explorer les relations entre comptes sur un graphe transactionnel",
    4: "Sélectionner une période et examiner les indicateurs temporels",
    5: "Générer une alerte, modifier son statut et conserver son historique",
    6: "Vérifier le contrôle d'accès selon le profil utilisateur",
    7: "Vérifier le déclenchement, le contenu et la traçabilité des notifications envoyées vers "
       "des coordonnées de test",
}
resultats = defaultdict(lambda: {"echec": False, "ignore": False, "proprietes": {}})


def pytest_addoption(parser):
    parser.addoption("--tableau", action="store_true", help=f"écrit tests/{FICHIER.name}")


def pytest_collection_modifyitems(items):
    for item in items:
        marque = item.get_closest_marker("fonctionnel")
        if marque:
            item.user_properties += list(marque.kwargs.items())


def pytest_runtest_logreport(report):
    r = resultats[report.nodeid]
    r["echec"] |= report.failed
    r["ignore"] |= report.skipped
    r["proprietes"].update(report.user_properties)


def _etat(r):
    return "**Non conforme**" if r["echec"] else "Non exécuté" if r["ignore"] else "Conforme"


def _cellule(texte):
    return str(texte).replace("|", "\\|").replace("\n", " ")


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    if not session.config.getoption("--tableau") or hasattr(session.config, "workerinput"):
        return
    reussis = sum(not (r["echec"] or r["ignore"]) for r in resultats.values())
    fonctionnels = sorted((r for r in resultats.values() if "numero" in r["proprietes"]),
                          key=lambda r: r["proprietes"]["numero"])
    lignes = [
        "# Tableau de tests", "",
        f"Écrit par `pytest --tableau` le {datetime.now():%d/%m/%Y à %H:%M}, à partir des "
        "résultats de cette exécution. Ne pas modifier à la main.", "",
        f"**{reussis} tests réussis sur {len(resultats)}**, dont {len(fonctionnels)} tests "
        "fonctionnels.", "",
        "## Tests fonctionnels (cahier des charges, §10.2)", "",
        "Ils passent par les vraies pages de l'application, avec une base temporaire et le "
        "fichier `donnees/demo_paysim.csv`."]
    for numero, texte in EXIGENCES.items():
        lignes += ["", f"### {numero}. {texte}", ""]
        siens = [r for r in fonctionnels if r["proprietes"]["exigence"] == numero]
        if not siens:
            lignes.append("**Aucun test exécuté.**")
            continue
        lignes += ["| N° | Étapes | Résultat attendu | Résultat obtenu | État |",
                   "|---|---|---|---|---|"]
        for r in siens:
            p = r["proprietes"]
            colonnes = (p["numero"], p["etapes"], p["attendu"], p.get("obtenu", "Aucun"))
            lignes.append(f"| {' | '.join(map(_cellule, colonnes))} | {_etat(r)} |")
    fichiers = defaultdict(lambda: [0, 0, 0])
    for nom, r in resultats.items():
        compte = fichiers[nom.split("::")[0].split("/")[-1]]
        compte[1 if r["echec"] else 2 if r["ignore"] else 0] += 1
    lignes += ["", "## Tous les tests pytest", "",
               "| Fichier | Réussis | Échoués | Non exécutés |", "|---|---|---|---|"]
    lignes += [f"| `{f}` | {a} | {b} | {c} |" for f, (a, b, c) in sorted(fichiers.items())]
    FICHIER.write_text("\n".join(lignes) + "\n", encoding="utf-8")
