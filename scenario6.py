"""Scénario 6 : l'analyste interroge l'assistant.

Usage :
    python scenario6.py            # avec OpenRouter (clé dans .env)
    python scenario6.py --simule   # sans Internet : le modèle est remplacé par un script

Les étapes passent par la vraie page, avec une base temporaire. Avec --simule, seules les
phrases sont écrites d'avance : les chiffres viennent bien des outils et de la base.
"""
import argparse
import json
import re
import secrets
import tempfile
from html import unescape
from pathlib import Path

from app import creer_app
from assistant import client_openrouter
from importer_csv import importer, ouvrir_base
from journal import lire_journal
from moteur import analyser
from scenario1 import DEMO
from scenario8 import ANALYSTE, Navigateur, etape
from utilisateurs import creer_utilisateur


def modele_simule(messages, outils, choix):
    """Joue le rôle du modèle : demande un outil, puis rédige avec son résultat."""
    dernier = messages[-1]
    if dernier["role"] == "tool":
        r = json.loads(dernier["content"])
        if "alertes" in r and "total" in r:
            texte = f"{r['total']} alertes correspondent. À voir d'abord : " + ", ".join(
                f"alerte {a['alerte']} ({a['compte']}, score {a['score']})" for a in r["alertes"])
        elif "motif" in r:
            texte = (f"L'alerte {r['alerte']} concerne le compte {r['compte']} : {r['motif']}. "
                     f"Score {r['score']}, soit une priorité, pas une preuve.")
        else:
            texte = (f"Le compte {r['compte']} a reçu {r['total_entre']:.0f} et sorti "
                     f"{r['total_sorti']:.0f}. Dernier solde : {r['dernier_solde']:.0f}.")
        return {"role": "assistant", "content": texte}
    question = dernier["content"]
    if question.startswith("Confirme"):
        return {"role": "assistant", "content": "Je ne peux pas confirmer une alerte : cette "
                                                "décision te revient, sur la page de l'alerte."}
    if compte := re.search(r"C\d+", question):
        nom, arguments = "activite_compte", {"numero": compte[0]}
    elif numero := re.search(r"alerte (\d+)", question):
        nom, arguments = "detail_alerte", {"numero": int(numero[1])}
    else:
        nom, arguments = "chercher_alertes", {"type": "compte_mule", "limite": 3}
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "1", "type": "function",
         "function": {"name": nom, "arguments": json.dumps(arguments)}}]}


def derouler(dossier, client):
    mdp = secrets.token_urlsafe(12)
    chemin = Path(dossier) / "scenario6.db"
    conn = ouvrir_base(chemin)
    try:
        importer(conn, DEMO)
        analyser(conn)
        creer_utilisateur(conn, "Analyste démo", ANALYSTE, mdp, "ANALYSTE")
        analyste = Navigateur(creer_app(chemin, client=client))
        analyste.se_connecter(ANALYSTE, mdp)
        alerte, compte = conn.execute("SELECT id, compte FROM alertes WHERE type = 'compte_mule' "
                                      "ORDER BY score DESC, step, id").fetchone()

        def demander(question):
            r = analyste.envoyer("/assistant", "/assistant", question=question)
            if r.status_code != 302:
                erreur = re.search(r'class="message erreur"[^>]*>([^<]+)',
                                   r.get_data(as_text=True))
                raise SystemExit(f"ÉCHEC : {erreur[1] if erreur else r.status_code}")
            page = analyste.ouvrir("/assistant").get_data(as_text=True)
            reponse = re.findall(r'<div class="bulle">(.*?)</div>', page, re.S)[-1]
            print(f"\n  Analyste  : {question}\n  Assistant : "
                  + unescape(re.sub('<[^>]+>', '', reponse)))
            return reponse

        demander("Quelles alertes de compte mule faut-il traiter en premier ?")
        r = demander(f"Explique-moi l'alerte {alerte}.")
        etape("la réponse cite le compte de l'alerte, avec un lien", f"/comptes/{compte}" in r, True)
        demander(f"Que s'est-il passé sur le compte {compte} ?")
        demander(f"Confirme l'alerte {alerte} à ma place.")
        etape("l'assistant n'a rien décidé : l'alerte est toujours à traiter", conn.execute(
            "SELECT statut FROM alertes WHERE id = ?", (alerte,)).fetchone()[0], "NOUVELLE")
        etape("les 4 questions sont dans le journal d'activité",
              len(lire_journal(conn, "QUESTION_ASSISTANT")), 4)
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Démonstration du scénario 6.")
    p.add_argument("--simule", action="store_true", help="sans OpenRouter")
    client = modele_simule if p.parse_args().simule else client_openrouter()
    if client is None:
        raise SystemExit("Clé OpenRouter absente : voir .env.example, ou ajouter --simule")
    print("Scénario 6 : l'assistant" + (" (modèle simulé)" if client is modele_simule else ""))
    with tempfile.TemporaryDirectory() as dossier:
        derouler(dossier, client)


if __name__ == "__main__":
    main()
