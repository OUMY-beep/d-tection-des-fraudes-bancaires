"""Tests de l'assistant. Aucun appel à Internet : le modèle est remplacé par un script."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import assistant as a
from app import creer_app
from importer_csv import enregistrer, ouvrir_base
from journal import lire_journal
from scenario6 import derouler, modele_simule
from scenario8 import Navigateur
from utilisateurs import creer_utilisateur

MDP = "mot-de-passe-1"


def demande(nom, arguments, id_="1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": id_, "type": "function", "function": {"name": nom, "arguments": arguments}}]}


def texte(contenu):
    return {"role": "assistant", "content": contenu}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.conn = ouvrir_base(self.dossier / "t.db")
        self.addCleanup(self.conn.close)
        with self.conn:
            enregistrer(self.conn, None, [(1, "TRANSFER", 10, "C1", 10, 0, "C2", 0, 10, None, 0)])
            self.conn.execute("INSERT INTO alertes (type, compte, step, score, explication) "
                              "VALUES ('circuit', 'C1', 1, 70, 'motif')")
            self.conn.execute("INSERT INTO alerte_transactions VALUES (1, 1)")


class TestOutils(Base):
    def test_resultats(self):
        def lire(nom, **arguments):
            return a.executer(self.conn, nom, json.dumps(arguments))
        self.assertEqual(lire("vue_ensemble")["alertes_par_statut"], {"NOUVELLE": 1})
        self.assertEqual(lire("chercher_alertes", risque="moyen", limite=99)["total"], 1)
        self.assertEqual(lire("chercher_alertes", risque="eleve")["total"], 0)
        self.assertEqual(lire("detail_alerte", numero=1)["operations"][0]["vers"], "C2")
        self.assertEqual(lire("activite_compte", numero="c1")["total_sorti"], 10)
        self.assertEqual(set(lire("regles_detection")["poids"]), set(a.bareme.REGLES))

    def test_demandes_invalides(self):
        for nom, arguments in [("supprimer", "{}"), ("detail_alerte", "{"), ("detail_alerte", "[]"),
                               ("detail_alerte", "{}"), ("detail_alerte", '{"numero": "x"}'),
                               ("detail_alerte", '{"numero": 99}'),
                               ("detail_alerte", '{"numero": 1e999}'),
                               ("chercher_alertes", '{"statut": "x"}'),
                               ("chercher_alertes", '{"conn": 1}'),
                               ("activite_compte", '{"numero": "C404"}')]:
            self.assertIn("erreur", a.executer(self.conn, nom, arguments), (nom, arguments))


class TestDialogue(Base):
    def test_outil_puis_reponse_avec_contexte(self):
        recus = []

        def client(messages, outils, choix):
            recus.append(list(messages))
            return demande("detail_alerte", '{"numero": 1}') if len(recus) == 1 else texte(" ok ")
        outils = []
        self.assertEqual(a.repondre(self.conn, client, [("q1", "r1")], "q2", outils), "ok")
        self.assertEqual(outils, ["detail_alerte"])
        self.assertEqual([m["role"] for m in recus[1]],
                         ["system", "user", "assistant", "user", "assistant", "tool"])
        self.assertIn("motif", recus[1][-1]["content"])

    def test_nombre_d_appels_limite(self):
        choix_recus = []

        def client(messages, outils, choix):
            choix_recus.append(choix)
            return demande("vue_ensemble", "")
        with self.assertRaises(a.AssistantIndisponible):
            a.repondre(self.conn, client, [], "q", [])
        self.assertEqual(choix_recus, ["auto"] * (a.APPELS_MAX - 1) + ["none"])

    def test_mise_en_forme_sans_injection(self):
        html = str(a.mettre_en_forme(self.conn, "<script> **alerte 1**, alerte 9, C1 et C404",
                                     lambda e, **k: f"/{e}/{list(k.values())[0]}"))
        self.assertEqual(html, '&lt;script&gt; <strong><a href="/alerte/1">alerte 1</a></strong>, '
                               'alerte 9, <a href="/compte/C1">C1</a> et C404')


class TestOpenRouter(unittest.TestCase):
    def test_reglages(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict("os.environ", clear=True):
            f = Path(t) / ".env"
            self.assertEqual(a.lire_reglages(f), (None, a.MODELE_PAR_DEFAUT))
            f.write_text("# OPENROUTER_API_KEY=non\nOPENROUTER_API_KEY = 'abc'\n", "utf-8")
            self.assertEqual(a.lire_reglages(f), ("abc", a.MODELE_PAR_DEFAUT))

    def appeler(self, **reponse):
        with mock.patch("assistant.lire_reglages", return_value=("cle-secrete", "x/y")), \
                mock.patch("urllib.request.urlopen", **reponse) as envoi:
            return a.client_openrouter()([], a.DEFINITIONS, "auto"), envoi

    def test_reponse(self):
        corps = io.BytesIO(json.dumps({"choices": [{"message": texte("ok")}]}).encode())
        message, envoi = self.appeler(return_value=corps)
        self.assertEqual(message, texte("ok"))
        requete = envoi.call_args[0][0]
        self.assertEqual(requete.get_header("Authorization"), "Bearer cle-secrete")
        self.assertEqual(json.loads(requete.data)["model"], "x/y")

    def test_erreurs_lisibles_sans_la_cle(self):
        cas = [({"side_effect": urllib.error.HTTPError("u", 401, "", {}, None)}, "refusée"),
               ({"side_effect": urllib.error.HTTPError("u", 429, "", {}, None)}, "Trop de"),
               ({"side_effect": TimeoutError()}, "ne répond pas"),
               ({"return_value": io.BytesIO(b"<html>")}, "ne répond pas"),
               ({"return_value": io.BytesIO(b'{"choices": []}')}, "ne répond pas"),
               ({"return_value": io.BytesIO(b'{"error": {"code": 402}}')}, "Crédit")]
        for reponse, attendu in cas:
            with self.assertRaisesRegex(a.AssistantIndisponible, attendu) as e:
                self.appeler(**reponse)
            self.assertNotIn("cle-secrete", str(e.exception))


class TestPage(Base):
    def navigateur(self, client, role="ANALYSTE"):
        email = f"{role.lower()}@x.ma"
        if not self.conn.execute("SELECT 1 FROM utilisateurs WHERE email = ?", (email,)).fetchone():
            creer_utilisateur(self.conn, "Nom", email, MDP, role)
        n = Navigateur(creer_app(self.dossier / "t.db", client=client))
        self.assertTrue(n.se_connecter(email, MDP))
        return n

    def test_discussion_journal_et_effacement(self):
        n = self.navigateur(modele_simule)
        self.assertEqual(n.envoyer("/assistant", question="Explique l'alerte 1").status_code, 302)
        self.assertIn('<a href="/alertes/1">alerte 1</a>',
                      n.ouvrir("/assistant").get_data(as_text=True))
        self.assertEqual(lire_journal(self.conn)[0][1::3], ("QUESTION_ASSISTANT",
                                                            "outils : detail_alerte"))
        n.envoyer("/assistant/effacer")
        self.assertNotIn("bulle", n.ouvrir("/assistant").get_data(as_text=True)
                         .replace("icone", ""))

    def test_panne_garde_la_question(self):
        def panne(*_):
            raise a.AssistantIndisponible("Panne <x>")
        r = self.navigateur(panne).envoyer("/assistant", question="Ma question")
        page = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 502)
        self.assertIn("Panne &lt;x&gt;", page)
        self.assertIn(">Ma question</textarea>", page)

    def test_acces_et_questions_refusees(self):
        self.assertEqual(self.navigateur(modele_simule, "ADMIN").ouvrir("/assistant").status_code,
                         403)
        n = self.navigateur(modele_simule)
        for question in ("", " ", "x" * (a.QUESTION_MAX + 1)):
            self.assertEqual(n.envoyer("/assistant", question=question).status_code, 400)
        with mock.patch("app.client_openrouter", return_value=None):
            n = self.navigateur(None)
            self.assertIn("Clé OpenRouter manquante", n.ouvrir("/assistant").get_data(as_text=True))
            self.assertEqual(n.envoyer("/assistant", question="q").status_code, 503)


class TestScenario6(unittest.TestCase):
    def test_deroulement(self):
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()) as s:
            derouler(t, modele_simule)
        self.assertEqual(s.getvalue().count("  OK  "), 3)


if __name__ == "__main__":
    unittest.main()
