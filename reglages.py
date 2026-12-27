"""Réglages privés (clés, mots de passe), lus dans l'environnement ou dans .env."""
import os

from importer_csv import RACINE

FICHIER = RACINE / ".env"


def lire(*noms, fichier=FICHIER):
    """Valeurs demandées, None si absentes. Relues à chaque appel : pas de redémarrage.

    L'environnement l'emporte, même vide : les tests s'en servent pour couper l'envoi."""
    valeurs = {}
    if fichier.is_file():
        for ligne in fichier.read_text(encoding="utf-8-sig").splitlines():
            nom, egal, valeur = ligne.partition("=")
            if egal and not nom.lstrip().startswith("#"):
                valeurs[nom.strip()] = valeur.strip().strip("\"'")
    return [os.environ.get(n, valeurs.get(n)) or None for n in noms]
