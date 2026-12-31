"""Importe un fichier CSV au format PaySim dans la base SQLite.

Usage : python importer_csv.py donnees/demo_paysim.csv [--base fraude.db]

Les lignes invalides sont écartées et listées dans rejets/. Ce rapport garde les
colonnes d'origine : une fois corrigé, il peut être importé à son tour.
"""
import argparse
import csv
import hashlib
import math
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent
SCHEMA = RACINE / "sql" / "schema.sql"
MIGRATIONS = {2: RACINE / "sql" / "migration_v3.sql", 3: RACINE / "sql" / "migration_v4.sql",
              4: RACINE / "sql" / "migration_v5.sql", 5: RACINE / "sql" / "migration_v6.sql",
              6: RACINE / "sql" / "migration_v7.sql"}
BASE = RACINE / "fraude.db"
REJETS = RACINE / "rejets"
TAILLE_LOT = 10_000
VERSION_SCHEMA = 7  # identique à PRAGMA user_version dans la dernière migration

TYPES = {"CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"}
SOLDES = ["oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest"]
OBLIGATOIRES = ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig",
                "nameDest", "oldbalanceDest", "newbalanceDest"]
ENTIER = re.compile(r"[0-9]{1,9}")
COMPTE = re.compile(r"[CM][0-9]{1,20}")


class ImportRefuse(Exception):
    """Le fichier entier est refusé : rien n'est enregistré."""


class DejaImporte(ImportRefuse):
    """Un fichier au contenu identique est déjà dans la base."""


@dataclass
class Resultat:
    import_id: int
    valides: int
    rejetees: int
    rapport: Path | None


def ouvrir_base(chemin=BASE):
    """Ouvre la base, crée les tables si elle est vide et met à jour une base plus ancienne."""
    conn = sqlite3.connect(chemin, timeout=60)  # une analyse en cours bloque les écritures
    conn.execute("PRAGMA foreign_keys = ON")
    # Cache de 256 Mo maximum : avec celui par défaut, un gros import est ~7 fois plus lent.
    conn.execute("PRAGMA cache_size = -262144")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'").fetchone():
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    while (version := conn.execute("PRAGMA user_version").fetchone()[0]) in MIGRATIONS:
        conn.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
    if conn.execute("PRAGMA user_version").fetchone()[0] != VERSION_SCHEMA:
        conn.close()
        raise SystemExit(f"{chemin} utilise un ancien schéma : renomme ou supprime ce fichier, "
                         "puis réimporte tes CSV.")
    return conn


def lire_montant(texte):
    """Renvoie un nombre fini et positif, ou None."""
    try:
        valeur = float(texte)
    except ValueError:
        return None
    return valeur if math.isfinite(valeur) and valeur >= 0 else None


def valider(ligne):
    """Renvoie (valeurs à enregistrer, erreurs) pour une ligne du CSV.

    La cohérence entre montant et soldes n'est pas exigée : PaySim lui-même
    contient de nombreuses transactions normales qui ne la respectent pas.
    """
    if None in ligne or None in ligne.values():
        return None, ["nombre de colonnes incorrect"]
    v = {cle: texte.strip() for cle, texte in ligne.items()}
    erreurs = []

    if not ENTIER.fullmatch(v["step"]) or int(v["step"]) < 1:
        erreurs.append("step : entier >= 1 attendu")
    if v["type"] not in TYPES:
        erreurs.append("type : valeur inconnue")
    nombres = {c: lire_montant(v[c]) for c in ["amount", *SOLDES]}
    erreurs += [f"{c} : nombre >= 0 attendu" for c, n in nombres.items() if n is None]
    for colonne in ("nameOrig", "nameDest"):
        if not COMPTE.fullmatch(v[colonne]):
            erreurs.append(f"{colonne} : C ou M suivi de chiffres attendu")
    if v["nameOrig"] == v["nameDest"]:
        erreurs.append("compte d'origine et destinataire identiques")
    # Colonnes facultatives : une transaction réelle n'est pas encore étiquetée.
    fraude, signalee = v.get("isFraud", ""), v.get("isFlaggedFraud", "")
    for colonne, valeur in (("isFraud", fraude), ("isFlaggedFraud", signalee)):
        if valeur not in ("", "0", "1"):
            erreurs.append(f"{colonne} : 0 ou 1 attendu")
    if erreurs:
        return None, erreurs

    return (
        int(v["step"]), v["type"], nombres["amount"],
        v["nameOrig"], nombres["oldbalanceOrg"], nombres["newbalanceOrig"],
        v["nameDest"], nombres["oldbalanceDest"], nombres["newbalanceDest"],
        int(fraude) if fraude else None, int(signalee or 0),
    ), []


def enregistrer(conn, import_id, lot):
    comptes = {numero for t in lot for numero in (t[3], t[6])}
    conn.executemany(
        "INSERT OR IGNORE INTO comptes (numero, type) VALUES (?, ?)",
        [(n, "MARCHAND" if n[0] == "M" else "CLIENT") for n in comptes],
    )
    conn.executemany(
        """INSERT INTO transactions (import_id, step, type, montant,
               compte_orig, ancien_solde_orig, nouveau_solde_orig,
               compte_dest, ancien_solde_dest, nouveau_solde_dest,
               fraude_reelle, signalee_par_regle)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(import_id, *t) for t in lot],
    )


def verifier_entete(colonnes):
    if not colonnes:
        raise ImportRefuse("le fichier est vide")
    manquantes = [c for c in OBLIGATOIRES if c not in colonnes]
    if manquantes:
        raise ImportRefuse("colonnes manquantes : " + ", ".join(manquantes)
                           + " (le séparateur attendu est la virgule)")
    if len(set(colonnes)) != len(colonnes):
        raise ImportRefuse("une colonne apparaît plusieurs fois")


def chemin_rejets(nom_fichier, empreinte, dossier=REJETS):
    return Path(dossier) / f"{Path(nom_fichier).stem}_{empreinte[:8]}_rejets.csv"


def importer(conn, fichier, dossier_rejets=REJETS):
    """Valide et enregistre un CSV, en une seule transaction SQL."""
    fichier = Path(fichier)
    with fichier.open("rb") as f:
        empreinte = hashlib.file_digest(f, "sha256").hexdigest()
    deja = conn.execute(
        "SELECT id, date_import FROM imports WHERE empreinte = ?", (empreinte,)
    ).fetchone()
    if deja:
        raise DejaImporte(f"fichier déjà importé (import n° {deja[0]}, {deja[1]} UTC)")

    rapport = chemin_rejets(fichier.name, empreinte, dossier_rejets)
    sortie = None
    valides = rejetees = 0
    lot = []
    try:
        with conn, fichier.open(encoding="utf-8-sig", newline="") as f:
            lecteur = csv.DictReader(f)
            colonnes = lecteur.fieldnames
            verifier_entete(colonnes)
            import_id = conn.execute(
                "INSERT INTO imports (nom_fichier, empreinte) VALUES (?, ?)",
                (fichier.name, empreinte),
            ).lastrowid
            for ligne in lecteur:
                valeurs, erreurs = valider(ligne)
                if erreurs:
                    rejetees += 1
                    if sortie is None:
                        rapport.parent.mkdir(parents=True, exist_ok=True)
                        sortie = rapport.open("w", encoding="utf-8", newline="")
                        ecrivain = csv.writer(sortie)
                        origine = [c for c in colonnes if c not in ("ligne", "raisons")]
                        ecrivain.writerow(["ligne", "raisons", *origine])
                    ecrivain.writerow([lecteur.line_num, " ; ".join(erreurs),
                                       *[ligne[c] for c in origine]])
                    continue
                valides += 1
                lot.append(valeurs)
                if len(lot) >= TAILLE_LOT:
                    enregistrer(conn, import_id, lot)
                    lot.clear()
            if not valides:
                detail = f" (voir {rapport})" if rejetees else ""
                raise ImportRefuse("aucune ligne valide" + detail)
            enregistrer(conn, import_id, lot)
            conn.execute(
                "UPDATE imports SET lignes_valides = ?, lignes_rejetees = ? WHERE id = ?",
                (valides, rejetees, import_id),
            )
    except UnicodeDecodeError as e:
        raise ImportRefuse("le fichier n'est pas encodé en UTF-8") from e
    except csv.Error as e:
        raise ImportRefuse(f"CSV illisible : {e}") from e
    finally:
        if sortie:
            sortie.close()
    return Resultat(import_id, valides, rejetees, rapport if rejetees else None)


def main():
    p = argparse.ArgumentParser(description="Importe un CSV PaySim dans la base.")
    p.add_argument("fichier", type=Path)
    p.add_argument("--base", type=Path, default=BASE)
    args = p.parse_args()
    if not args.fichier.is_file():
        sys.exit(f"Fichier introuvable : {args.fichier}")
    conn = ouvrir_base(args.base)
    try:
        r = importer(conn, args.fichier)
    except ImportRefuse as e:
        sys.exit(f"Import refusé : {e}")
    finally:
        conn.close()
    print(f"Import n° {r.import_id} : {r.valides} lignes enregistrées, {r.rejetees} rejetées")
    if r.rapport:
        print(f"Lignes rejetées : {r.rapport}")


if __name__ == "__main__":
    main()
