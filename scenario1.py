"""Scénario 1 : importer le CSV de démo, puis retrouver les comptes vidés.

Usage : python scenario1.py [--base fraude.db] [--fichier donnees/demo_paysim.csv]

La recherche se fait dans la base, sans utiliser l'étiquette de fraude.
"""
import argparse
from pathlib import Path

from importer_csv import BASE, RACINE, ImportRefuse, importer, ouvrir_base

DEMO = RACINE / "donnees" / "demo_paysim.csv"
DELAI = 2  # heures maximum entre le virement et le retrait

# Un virement de tout le solde, puis un retrait du même montant par le destinataire.
COMPTES_VIDES = """
SELECT v.step, r.step, v.montant, v.compte_orig, v.compte_dest
FROM transactions AS v
JOIN transactions AS r ON r.compte_orig = v.compte_dest
WHERE v.type = 'TRANSFER' AND r.type = 'CASH_OUT'
  AND v.montant > 0 AND v.montant = v.ancien_solde_orig
  AND r.montant = v.montant
  AND r.step BETWEEN v.step AND v.step + :delai
ORDER BY v.step, v.id
"""


def comptes_vides(conn, delai=DELAI):
    return conn.execute(COMPTES_VIDES, {"delai": delai}).fetchall()


def main():
    p = argparse.ArgumentParser(description="Démonstration du scénario 1.")
    p.add_argument("--base", type=Path, default=BASE)
    p.add_argument("--fichier", type=Path, default=DEMO)
    args = p.parse_args()
    conn = ouvrir_base(args.base)

    print("1. Import et validation")
    try:
        r = importer(conn, args.fichier)
        print(f"   {r.valides} lignes enregistrées, {r.rejetees} rejetées")
    except ImportRefuse as e:
        print(f"   Import refusé : {e}")

    print("2. Stockage")
    for table in ("imports", "comptes", "transactions"):
        print(f"   {table} : {conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]}")

    cas = comptes_vides(conn)
    print(f"3. Comptes vidés retrouvés : {len(cas)}")
    if cas:
        print(f"   {'virement':>8} {'retrait':>8} {'montant':>14}  {'victime':<12} complice")
    for virement, retrait, montant, victime, complice in cas:
        print(f"   {virement:>8} {retrait:>8} {montant:>14,.2f}  {victime:<12} {complice}")
    conn.close()


if __name__ == "__main__":
    main()
