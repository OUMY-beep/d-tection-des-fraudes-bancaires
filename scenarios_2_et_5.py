"""Scénarios 2 (fractionnement) et 5 (circuit), de l'import à la décision.

Usage : python scenarios_2_et_5.py

La démonstration utilise une base temporaire en mémoire : elle peut être relancée
autant de fois que voulu et ne touche pas à fraude.db.
"""
from importer_csv import importer, ouvrir_base
from moteur import (afficher_alertes, afficher_historique, analyser, historique,
                    lister_alertes, traiter)
from scenario1 import DEMO


def main():
    conn = ouvrir_base(":memory:")
    print(f"Import : {importer(conn, DEMO).valides} transactions")
    b = analyser(conn)
    print(f"Analyse : {b.predictions} transactions notées, {len(b.creees)} alertes créées")
    analyste = conn.execute(
        """INSERT INTO utilisateurs (nom, email, mot_de_passe_hash, role)
           VALUES ('Analyste démo', 'demo@exemple.invalid', '!', 'ANALYSTE')""").lastrowid
    conn.commit()

    for numero, type_, decision, commentaire in [
        (2, "fractionnement", "CONFIRMEE", "Virements découpés pour rester sous 10 000"),
        (5, "circuit", "REJETEE", "Mouvements entre comptes d'une même famille"),
    ]:
        alertes = lister_alertes(conn, type_=type_)
        print(f"\n=== Scénario {numero} : {type_} ({len(alertes)} alertes)")
        afficher_alertes(alertes)
        alerte = alertes[0][0]
        traiter(conn, alerte, analyste, decision, commentaire)
        print(f"Historique de l'alerte {alerte} après décision :")
        afficher_historique(historique(conn, alerte))

    b = analyser(conn)
    print(f"\nNouvelle analyse : {len(b.creees)} alerte créée, les cas connus ne sont pas répétés")
    conn.close()


if __name__ == "__main__":
    main()
