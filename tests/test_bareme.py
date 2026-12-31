"""Tests du barème : versions, provenance, suggestions, et trace de chaque score."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as application
import bareme
from importer_csv import MIGRATIONS, SCHEMA, enregistrer, ouvrir_base
from moteur import analyser, expliquer, historique, traiter
from notifications import score_minimum
from scenario8 import Navigateur
from tableau_de_bord import compter_niveaux, lire_niveaux
from utilisateurs import creer_utilisateur

MDP = "mot-de-passe-1"
MOTIF = "Essai : trop de fractionnements rejetés"


def virement(step, montant=9000, orig="C1", dest="C2"):
    return (step, "TRANSFER", montant, orig, 1e6, 1e6 - montant, dest, 0, montant, None, 0)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chemin = Path(tmp.name) / "t.db"
        self.conn = ouvrir_base(self.chemin)
        self.addCleanup(self.conn.close)
        self.admin = creer_utilisateur(self.conn, "Adm", "adm@x.ma", MDP, "ADMIN")
        self.ana = creer_utilisateur(self.conn, "Ana", "ana@x.ma", MDP, "ANALYSTE")

    def fractionnement(self, debut=1, orig="C1", dest="C2"):
        with self.conn:
            enregistrer(self.conn, None, [virement(s, orig=orig, dest=dest)
                                          for s in range(debut, debut + 5)])
        return analyser(self.conn)

    def changer(self, **poids):
        return bareme.creer(self.conn, self.admin, {**bareme.POIDS_DEFAUT, **poids},
                            80, 60, MOTIF)


class TestVersions(Base):
    def test_initial_identique_au_code(self):
        # Les migrations et bareme.py doivent dire la même chose : version 1 (v6), puis
        # version 2 (v7) qui ajoute les deux nouvelles règles et devient active.
        b = bareme.lire(self.conn)
        self.assertEqual((b.id, b.poids, b.seuil_eleve, b.seuil_moyen),
                         (2, bareme.POIDS_DEFAUT, *bareme.SEUILS_INITIAUX.values()))
        self.assertEqual((bareme.INITIAL.id, bareme.INITIAL.poids), (b.id, b.poids))
        self.assertEqual(bareme.lire(self.conn, 1).poids, bareme.POIDS_INITIAUX)

    def test_nouvelle_version_et_provenance(self):
        id_ = self.changer(fractionnement=0.3)
        b = bareme.lire(self.conn)
        self.assertEqual((id_, b.poids["fractionnement"], b.auteur), (3, 0.3, "Adm"))
        origine = bareme.provenance(self.conn)
        self.assertEqual(origine["fractionnement"].id, 3)
        self.assertEqual(origine["circuit"].id, 1)
        self.assertEqual(origine["hausse_activite"].id, 2)
        self.assertEqual([v.id for v in bareme.versions(self.conn)], [3, 2, 1])
        journal = self.conn.execute("SELECT details FROM journal_activite "
                                    "WHERE action = 'CHANGEMENT_BAREME'").fetchone()[0]
        self.assertIn("fractionnement 0.6 → 0.3", journal)

    def test_changements_refuses(self):
        initial = bareme.POIDS_DEFAUT
        for args in [(self.ana, initial, 70, 50, MOTIF),            # pas administrateur
                     (self.admin, initial, 80, 60, MOTIF),          # rien ne change
                     (self.admin, initial, 50, 60, MOTIF),          # moyen > élevé
                     (self.admin, initial, 70, 50, "court"),        # motif trop court
                     (self.admin, {**initial, "circuit": 1.5}, 80, 60, MOTIF),
                     (self.admin, {"circuit": 0.5}, 80, 60, MOTIF)]:
            with self.subTest(args=args[1:4]), self.assertRaises(bareme.BaremeInvalide):
                bareme.creer(self.conn, *args)
        self.assertEqual(bareme.lire(self.conn).id, 2)


class TestTrace(Base):
    def test_score_garde_ce_qui_l_a_produit(self):
        self.fractionnement()
        proba, modele_id, bareme_id, score = self.conn.execute(
            "SELECT probabilite, modele_id, bareme_id, score FROM alertes WHERE id = 1").fetchone()
        self.assertIsNotNone(proba)
        self.assertEqual((modele_id, bareme_id), (1, 2))
        traiter(self.conn, 1, self.ana, "REJETEE", "ok")
        self.assertEqual([(e[1], e[5], e[6]) for e in historique(self.conn, 1)],
                         [("CREATION", proba, 2), ("REJETEE", proba, 2)])

    def test_nouveau_poids_pour_les_scores_suivants(self):
        self.fractionnement()
        avant = self.conn.execute("SELECT score FROM alertes WHERE id = 1").fetchone()[0]
        self.changer(fractionnement=0.3)
        self.fractionnement(debut=100, orig="C5", dest="C6")
        lignes = self.conn.execute("SELECT id, score, bareme_id FROM alertes ORDER BY id").fetchall()
        self.assertEqual(lignes[0], (1, avant, 2))  # l'ancienne alerte n'est pas recalculée
        self.assertEqual(lignes[1][2], 3)
        self.assertLess(lignes[1][1], avant)
        # L'explication reprend les poids qui ont donné chaque score.
        self.assertEqual(expliquer(self.conn, 1, "fractionnement")["signaux"][0][2], 0.6)
        self.assertEqual(expliquer(self.conn, 2, "fractionnement")["signaux"][0][2], 0.3)

    def test_seuils_appliques_tout_de_suite(self):
        self.fractionnement()  # score 60 : risque moyen
        nombres = lambda: {n["code"]: n["nombre"] for n in compter_niveaux(self.conn)}
        self.assertEqual(nombres()["moyen"], 1)
        bareme.creer(self.conn, self.admin, bareme.POIDS_DEFAUT, 60, 40, MOTIF)
        self.assertEqual(nombres()["eleve"], 1)
        self.assertEqual(lire_niveaux(self.conn)[0][2], 60)
        self.assertEqual(score_minimum(self.conn), 60)


class TestSuggestions(Base):
    def test_taux_de_confirmation(self):
        for i in range(3):
            self.fractionnement(debut=1 + 100 * i, orig=f"C{10 + i}", dest=f"C{20 + i}")
        for alerte, decision in [(1, "REJETEE"), (2, "REJETEE"), (3, "CONFIRMEE")]:
            traiter(self.conn, alerte, self.ana, decision)
        s = {x["regle"]: x for x in bareme.suggerer(self.conn)}
        f = s["fractionnement"]
        self.assertEqual((f["decisions"], f["confirmees"], f["fiable"]), (3, 1, False))
        self.assertEqual(f["suggestion"], round((1 + bareme.A_PRIORI * 0.6) / 13, 2))
        self.assertEqual(s["circuit"]["suggestion"], 0.7)  # sans décision, le poids reste


class TestMigration(unittest.TestCase):
    def test_base_v5_mise_a_jour(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "v5.db"
            c = sqlite3.connect(chemin)
            c.executescript(SCHEMA.read_text(encoding="utf-8"))
            for version in (2, 3, 4):
                c.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            c.executescript("""
                INSERT INTO comptes VALUES ('C1', 'CLIENT'), ('C2', 'CLIENT');
                INSERT INTO transactions (id, step, type, montant, compte_orig, ancien_solde_orig,
                    nouveau_solde_orig, compte_dest, ancien_solde_dest, nouveau_solde_dest)
                    VALUES (1, 1, 'TRANSFER', 10, 'C1', 10, 0, 'C2', 0, 10);
                INSERT INTO modeles (id, nom, version, algorithme, seuil, actif)
                    VALUES (1, 'm', 'v', 'X', 0.5, 1);
                INSERT INTO predictions (transaction_id, modele_id, probabilite, fraude_predite)
                    VALUES (1, 1, 0.9, 1);
                INSERT INTO utilisateurs (id, nom, email, mot_de_passe_hash, role)
                    VALUES (1, 'Ana', 'a@x', '!', 'ANALYSTE');
                INSERT INTO alertes (id, type, compte, step, score, explication)
                    VALUES (1, 'compte_vide', 'C1', 1, 94, 'x');
                INSERT INTO alertes (id, type, compte, step, score, explication, statut,
                                     traitee_par, date_traitement)
                    VALUES (2, 'circuit', 'C2', 1, 70, 'y', 'REJETEE', 1, '2026-01-01');
                INSERT INTO alerte_transactions VALUES (1, 1);
                INSERT INTO historique_alertes (alerte_id, evenement, score)
                    VALUES (1, 'CREATION', 94);""")
            c.close()
            conn = ouvrir_base(chemin)
            try:
                self.assertEqual(conn.execute(
                    "SELECT score, probabilite, modele_id, bareme_id FROM alertes "
                    "WHERE id = 1").fetchone(), (94, 0.9, 1, 1))
                # Version 7 : la décision passée est reprise, le nouveau barème est actif et
                # l'analyse suivante repart du début, pour les deux nouvelles règles.
                self.assertEqual(conn.execute(
                    "SELECT id, statut, decision FROM alertes ORDER BY id").fetchall(),
                    [(1, "NOUVELLE", None), (2, "REJETEE", "REJETEE")])
                b = bareme.lire(conn)
                self.assertEqual((b.id, b.poids), (2, bareme.POIDS_DEFAUT))
                self.assertEqual(conn.execute(
                    "SELECT derniere_transaction FROM etat_analyse").fetchone(), (0,))
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(conn.execute(
                    "SELECT bareme_id, probabilite FROM historique_alertes").fetchone(), (1, None))
            finally:
                conn.close()


class TestPage(Base):
    def navigateur(self, email):
        n = Navigateur(application.creer_app(self.chemin, self.chemin.parent / "rejets"))
        self.assertTrue(n.se_connecter(email, MDP))
        return n

    def formulaire(self, **changes):
        champs = {f"poids_{r}": str(round(100 * p)) for r, p in bareme.POIDS_DEFAUT.items()}
        return {**champs, "seuil_eleve": "80", "seuil_moyen": "60", "motif": MOTIF, **changes}

    def test_administrateur_change_le_bareme(self):
        n = self.navigateur("adm@x.ma")
        page = n.ouvrir("/administration").get_data(as_text=True)
        self.assertIn("Valeurs initiales du projet", page)
        r = n.envoyer("/administration/bareme", "/administration",
                      **self.formulaire(poids_circuit="55"))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(bareme.lire(self.conn).poids["circuit"], 0.55)
        r = n.envoyer("/administration/bareme", "/administration",
                      **self.formulaire(seuil_eleve="x"))
        self.assertEqual(bareme.lire(self.conn).id, 3)  # refusé, rien n'est créé

    def test_analyste_refuse(self):
        n = self.navigateur("ana@x.ma")
        r = n.envoyer("/administration/bareme", "/alertes", **self.formulaire(poids_circuit="55"))
        self.assertIn(r.status_code, (302, 403))
        self.assertEqual(bareme.lire(self.conn).id, 2)


if __name__ == "__main__":
    unittest.main()
