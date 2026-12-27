"""Script unique : importe un CSV et crée les alertes motivées.

Usage : python detecter.py donnees/demo_paysim.csv [--base fraude.db] [--limite 20]

Enchaîne validation, stockage, modèle, règles et alertes. Peut être relancé sans
risque : un fichier déjà importé n'est pas dupliqué et les cas connus non plus.
"""
import argparse
import sys
from pathlib import Path

from importer_csv import BASE, DejaImporte, ImportRefuse, importer, ouvrir_base
from moteur import afficher_alertes, analyser, lister_alertes
from notifications import envoyer, lire_smtp


def detecter(conn, fichier):
    """Renvoie (résultat de l'import ou None si déjà importé, bilan de l'analyse)."""
    try:
        resultat = importer(conn, fichier)
    except DejaImporte:
        resultat = None  # l'analyse est relancée : elle a pu être interrompue
    return resultat, analyser(conn)


def main():
    p = argparse.ArgumentParser(description="Importe un CSV et crée les alertes motivées.")
    p.add_argument("fichier", type=Path)
    p.add_argument("--base", type=Path, default=BASE)
    p.add_argument("--limite", type=int, default=20, help="nombre d'alertes affichées")
    args = p.parse_args()
    if not args.fichier.is_file():
        sys.exit(f"Fichier introuvable : {args.fichier}")

    conn = ouvrir_base(args.base)
    try:
        resultat, bilan = detecter(conn, args.fichier)
        if resultat is None:
            print("Import  : fichier déjà importé, rien n'est ajouté")
        else:
            print(f"Import  : {resultat.valides} lignes enregistrées, "
                  f"{resultat.rejetees} rejetées")
            if resultat.rapport:
                print(f"          lignes rejetées : {resultat.rapport}")
        print(f"Analyse : {bilan.predictions} transactions notées")
        print(f"Alertes : {len(bilan.creees)} créées, {len(bilan.mises_a_jour)} mises à jour")
        envoyees, echecs = envoyer(conn, lire_smtp())
        if envoyees or echecs:
            print(f"Clients : {envoyees} notifications envoyées, {echecs} en échec")
        concernees = {*bilan.creees, *bilan.mises_a_jour}
        alertes = [a for a in lister_alertes(conn) if a[0] in concernees]
        if alertes:
            print()
            afficher_alertes(alertes[:max(args.limite, 0)])
            if len(alertes) > args.limite:
                print(f"... {len(alertes) - args.limite} autres : python moteur.py alertes")
    except ImportRefuse as e:
        sys.exit(f"Import refusé : {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
