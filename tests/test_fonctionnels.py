"""Tests fonctionnels du §10.2 du cahier des charges, par les vraies pages de l'application.

Chaque test note ce qu'il a observé (constater) : pytest --tableau l'écrit dans le tableau.
"""
import html
import re

import pytest

from app import creer_app
from importer_csv import ouvrir_base
from journal import lire_journal
from moteur import analyser
from notifications import TYPES_NOTIFIES, lister
from scenario1 import DEMO
from scenario8 import Navigateur
from scenario9 import BOITE, VIREMENT, ServeurTest
from utilisateurs import creer_utilisateur

MDP = "mot-de-passe-1"
ENTETE = ("step,type,amount,nameOrig,oldbalanceOrg,newbalanceOrig,nameDest,oldbalanceDest,"
          "newbalanceDest\n")


class Plateforme:
    """L'application, sa base temporaire et un navigateur par rôle."""

    def __init__(self, dossier):
        self.dossier, self.smtp = dossier, None
        self.conn = ouvrir_base(dossier / "t.db")
        creer_utilisateur(self.conn, "Ana", "ana@exemple.invalid", MDP, "ANALYSTE")
        creer_utilisateur(self.conn, "Adm", "adm@exemple.invalid", MDP, "ADMIN")
        self.app = creer_app(dossier / "t.db", dossier / "rejets", lire_smtp=lambda: self.smtp)
        self.analyste, self.admin = Navigateur(self.app), Navigateur(self.app)
        assert self.analyste.se_connecter("ana@exemple.invalid", MDP)
        assert self.admin.se_connecter("adm@exemple.invalid", MDP)

    def importer(self, fichier):
        with fichier.open("rb") as f:
            return self.analyste.envoyer("/transactions/import", fichier=(f, fichier.name))

    def importer_texte(self, nom, texte):
        (self.dossier / nom).write_text(texte, encoding="utf-8")
        return self.importer(self.dossier / nom)

    def lire(self, page):
        r = self.analyste.ouvrir(page)
        assert r.status_code == 200, page
        return html.unescape(r.get_data(as_text=True))

    def valeur(self, sql, *parametres):
        return self.conn.execute(sql, parametres).fetchone()[0]

    def virer(self, emetteur, dest, **champs):
        """Saisit une transaction ; renvoie la page de résultat."""
        r = self.analyste.envoyer("/transactions/nouvelle",
                                  **{**VIREMENT, "nameOrig": emetteur, "nameDest": dest, **champs})
        assert r.status_code == 302
        return self.lire(r.headers["Location"])


def ouvrir(dossier):
    p = Plateforme(dossier)
    yield p
    p.conn.close()


@pytest.fixture
def vide(tmp_path):
    yield from ouvrir(tmp_path)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """Plateforme où le fichier de démonstration a été importé par la page d'import."""
    for p in ouvrir(tmp_path_factory.mktemp("demo")):
        assert p.importer(DEMO).status_code == 200
        yield p


@pytest.fixture
def constater(record_property):
    return lambda texte: record_property("obtenu", texte)


def fonctionnel(numero, exigence, etapes, attendu):
    return pytest.mark.fonctionnel(numero=numero, exigence=exigence, etapes=etapes,
                                   attendu=attendu)


# --- 1. Import

@fonctionnel("TF-01", 1, "Importer le CSV de démonstration, puis ouvrir la liste et un détail",
             "Toutes les lignes sont enregistrées et consultables")
def test_import_valide(demo, constater):
    with DEMO.open(encoding="utf-8") as f:
        lignes = sum(1 for _ in f) - 1
    enregistrees = demo.valeur("SELECT COUNT(*) FROM transactions WHERE import_id = 1")
    assert enregistrees == lignes
    liens = set(re.findall(r'href="(/transactions/\d+)"', demo.lire("/transactions")))
    assert len(liens) == 50
    numero = liens.pop()
    compte = demo.valeur("SELECT compte_orig FROM transactions WHERE id = ?",
                         int(numero.rsplit("/", 1)[1]))
    assert compte in demo.lire(numero)
    constater(f"{enregistrees} lignes sur {lignes} ; liste et détail affichés")


@fonctionnel("TF-02", 1, "Importer un fichier sans les colonnes obligatoires",
             "Import refusé avec un message, rien n'est enregistré")
def test_fichier_incorrect(vide, constater):
    r = vide.importer_texte("mauvais.csv", "nom,age\nX,3\n")
    assert r.status_code == 400
    assert "Import refusé" in r.get_data(as_text=True)
    assert vide.valeur("SELECT COUNT(*) FROM transactions") == 0
    constater("Import refusé, 0 transaction enregistrée")


@fonctionnel("TF-03", 1, "Importer un fichier avec une ligne valide et une ligne à montant négatif",
             "La ligne valide est gardée, l'autre est écartée avec sa raison")
def test_lignes_invalides(vide, constater):
    r = vide.importer_texte("mixte.csv", ENTETE + "1,PAYMENT,5,C1,10,5,M1,0,0\n"
                                                  "2,PAYMENT,-5,C2,10,5,M1,0,0\n")
    assert r.status_code == 200
    assert vide.valeur("SELECT COUNT(*) FROM transactions") == 1
    rapport = vide.analyste.ouvrir("/imports/1/rejets")
    assert rapport.status_code == 200
    texte = rapport.get_data(as_text=True)
    rapport.close()
    assert "C2" in texte and "C1" not in texte
    constater("1 ligne gardée, 1 rejetée et listée dans le rapport téléchargé")


# --- 2. Détection et score

@fonctionnel("TF-04", 2, "Importer le fichier de démonstration, puis ouvrir l'alerte prioritaire",
             "Les alertes sont créées ; score, niveau de risque et facteurs sont affichés")
def test_score_affiche(demo, constater):
    total = demo.valeur("SELECT COUNT(*) FROM alertes")
    types = demo.valeur("SELECT COUNT(DISTINCT type) FROM alertes")
    assert types == 8  # les sept règles et le modèle
    premiere = re.search(r'href="(/alertes/\d+)"', demo.lire("/alertes"))[1]
    page = demo.lire(premiere)
    score = int(re.search(r'aria-label="Score (\d+) sur 100"', page)[1])
    assert score == demo.valeur("SELECT MAX(score) FROM alertes")
    assert "Risque élevé" in page and "Facteurs explicatifs" in page
    constater(f"{total} alertes de {types} types ; première : score {score}, risque élevé")


@fonctionnel("TF-05", 2, "Saisir un virement de tout le solde, puis un paiement ordinaire",
             "Le virement est jugé suspect et crée une alerte, le paiement non")
def test_transaction_soumise(vide, constater):
    assert "Suspecte" in vide.virer("C7001", "C7002")
    assert vide.valeur("SELECT COUNT(*) FROM alertes WHERE compte = 'C7001'") == 1
    score = vide.valeur("SELECT score FROM alertes")
    assert "Suspecte" not in vide.virer("C7003", "M7004", type="PAYMENT", amount="20")
    assert vide.valeur("SELECT COUNT(*) FROM alertes") == 1
    constater(f"Virement : alerte de score {score} ; paiement : aucune alerte")


# --- 3. Graphe

@fonctionnel("TF-06", 3, "Ouvrir une alerte « compte mule », puis suivre un compte du graphe",
             "Le graphe montre tous les comptes de l'alerte et mène à leurs opérations")
def test_graphe(demo, constater):
    alerte = demo.valeur("SELECT MIN(id) FROM alertes WHERE type = 'compte_mule'")
    comptes = {c for ligne in demo.conn.execute(
        """SELECT t.compte_orig, t.compte_dest FROM transactions AS t
           JOIN alerte_transactions AS l ON l.transaction_id = t.id WHERE l.alerte_id = ?""",
        (alerte,)) for c in ligne}
    figure = re.search(r'<svg class="figure graphe".*?</svg>', demo.lire(f"/alertes/{alerte}"),
                       re.S)[0]
    dessines = set(re.findall(r'href="/comptes/(\w+)"', figure))
    assert comptes <= dessines and len(comptes) > 2
    mule = demo.valeur("SELECT compte FROM alertes WHERE id = ?", alerte)
    page = demo.lire(f"/comptes/{mule}")
    relies = comptes & set(re.findall(r'href="/comptes/(\w+)"', page))
    assert comptes - {mule} <= relies
    constater(f"{len(comptes)} comptes de l'alerte dessinés ; {len(comptes) - 1} relations "
              "retrouvées dans la page du compte")


# --- 4. Période

@fonctionnel("TF-07", 4, "Ouvrir un compte, puis choisir une période",
             "Opérations et indicateurs sont limités à la période")
def test_periode(vide, constater):
    vide.importer_texte("periode.csv", ENTETE + "".join(
        f"{step},PAYMENT,{montant},C1,1000,{1000 - montant},M{step},0,0\n"
        for step, montant in ((1, 10), (30, 20), (32, 30), (36, 40), (90, 50))))

    def indicateurs(page):
        return dict(re.findall(r"<div><dt>(.*?)</dt><dd>(.*?)</dd></div>", page))
    entier = indicateurs(vide.lire("/comptes/C1"))
    page = vide.lire("/comptes/C1?du=30&au=77")
    assert set(re.findall(r'href="/comptes/(M\d+)"', page)) == {"M30", "M32", "M36"}
    periode = indicateurs(page)
    assert entier["Opérations"] == "5"
    # Trois opérations en 48 h ; délais de 2 et 4 h ; 20 + 30 + 40.
    attendu = {"Opérations": "3", "Moyenne par 24 h": "1,5",
               "Délai médian entre opérations": "3 h", "Bénéficiaires différents": "3",
               "Total sorti": "90"}
    assert {k: periode[k] for k in attendu} == attendu
    constater("De 5 à 3 opérations ; 1,5 par 24 h, délai médian 3 h, 3 bénéficiaires, "
              "total sorti 90")


@fonctionnel("TF-08", 4, "Choisir une période sans opération, puis une période inversée",
             "La page l'indique, sans erreur")
def test_periode_vide_ou_inversee(demo, constater):
    compte = demo.valeur("SELECT compte FROM alertes LIMIT 1")
    assert "Aucune opération pendant cette période" in demo.lire(f"/comptes/{compte}?du=99999")
    assert "Période ignorée" in demo.lire(f"/comptes/{compte}?du=9&au=1")
    demo.lire(f"/comptes/{compte}?du=-{10**30}&au={10**30}")
    constater("Messages « Aucune opération » et « Période ignorée » affichés")


# --- 5. Alerte

@fonctionnel("TF-09", 5, "Créer une alerte, la prendre en charge, la commenter, la confirmer "
             "avec une note, tenter de la rejeter, puis la clôturer",
             "Nouvelle, En cours, Confirmée puis Clôturée ; le rejet est refusé ; chaque action "
             "reste dans l'historique avec son auteur")
def test_cycle_de_l_alerte(vide, constater):
    vide.virer("C7001", "C7002")
    statut = lambda: vide.valeur("SELECT statut FROM alertes")
    assert statut() == "NOUVELLE"
    vide.analyste.envoyer("/alertes/1/decision", statut="EN_COURS")
    assert statut() == "EN_COURS"
    assert "En cours d'analyse" in vide.lire("/alertes")  # toujours dans la liste à traiter
    vide.analyste.envoyer("/alertes/1/commentaire", commentaire="Relevé demandé")
    vide.analyste.envoyer("/alertes/1/decision", decision="CONFIRMEE", commentaire="Client appelé")
    vide.analyste.envoyer("/alertes/1/decision", decision="REJETEE")
    assert statut() == "CONFIRMEE"
    vide.analyste.envoyer("/alertes/1/decision", statut="CLOTUREE", commentaire="Dossier transmis")
    assert (statut(), vide.valeur("SELECT decision FROM alertes")) == ("CLOTUREE", "CONFIRMEE")
    evenements = vide.conn.execute(
        """SELECT h.evenement, u.nom FROM historique_alertes AS h
           LEFT JOIN utilisateurs AS u ON u.id = h.utilisateur_id ORDER BY h.id""").fetchall()
    assert evenements == [("CREATION", None), ("EN_COURS", "Ana"), ("COMMENTAIRE", "Ana"),
                          ("CONFIRMEE", "Ana"), ("CLOTUREE", "Ana")]
    page = vide.lire("/alertes/1")
    assert all(t in page for t in ("Client appelé", "Relevé demandé", "Dossier transmis"))
    constater("Nouvelle, En cours, Confirmée puis Clôturée ; rejet refusé ; "
              f"{len(evenements)} événements dans l'historique, auteur compris")


# --- 6. Accès

PAGES_ANALYSTE = ("/transactions", "/transactions/nouvelle", "/transactions/import", "/alertes",
                  "/alertes/1", "/comptes/C1", "/assistant")
PAGES_ADMIN = ("/administration", "/utilisateurs", "/journal")


@fonctionnel("TF-10", 6, "Ouvrir chaque page sans être connecté",
             "Retour à l'écran de connexion")
def test_sans_connexion(vide, constater):
    pages = ("/", "/notifications", *PAGES_ANALYSTE, *PAGES_ADMIN)
    visiteur = Navigateur(vide.app)
    assert {visiteur.ouvrir(p).headers.get("Location") for p in pages} == {"/connexion"}
    constater(f"{len(pages)} pages sur {len(pages)} renvoient à la connexion")


@fonctionnel("TF-11", 6, "Ouvrir les pages de l'autre rôle, en analyste puis en administrateur",
             "Accès refusé (403) et inscrit au journal")
def test_roles(vide, constater):
    assert {vide.analyste.ouvrir(p).status_code for p in PAGES_ADMIN} == {403}
    assert {vide.admin.ouvrir(p).status_code for p in PAGES_ANALYSTE} == {403}
    assert vide.admin.envoyer("/alertes/1/decision", decision="REJETEE").status_code == 403
    refus = len(lire_journal(vide.conn, "ACCES_REFUSE"))
    assert refus == len(PAGES_ADMIN) + len(PAGES_ANALYSTE) + 1
    constater(f"{refus} accès refusés, {refus} inscrits au journal")


# --- 7. Notifications

@fonctionnel("TF-12", 7, "Importer le fichier de démonstration, puis relancer l'analyse",
             "Une notification par alerte à risque élevé dont le titulaire paraît victime, "
             "sans doublon")
def test_declenchement(demo, constater):
    marques = ",".join("?" * len(TYPES_NOTIFIES))
    attendues = {i for (i,) in demo.conn.execute(
        f"SELECT id FROM alertes WHERE score >= 80 AND type IN ({marques})", TYPES_NOTIFIES)}
    assert attendues and {n["alerte_id"] for n in lister(demo.conn, limite=9999)} == attendues
    analyser(demo.conn)
    assert demo.valeur("SELECT COUNT(*) FROM notifications") == len(attendues)
    constater(f"{len(attendues)} notifications pour {len(attendues)} alertes concernées ; "
              "aucune de plus après une nouvelle analyse")


@fonctionnel("TF-13", 7, "Lire tous les messages créés",
             "Message prudent, sans fraude affirmée ni numéro de compte complet, "
             "vers une adresse fictive")
def test_contenu(demo, constater):
    envois = lister(demo.conn, limite=9999)
    assert envois
    for n in envois:
        assert "il ne s'agit pas d'une fraude confirmée" in n["message"]
        assert f"alerte {n['alerte_id']}" in n["message"]
        assert n["compte"] not in n["message"]
        assert n["adresse"].endswith("@exemple.invalid")
    constater(f"{len(envois)} messages conformes sur {len(envois)}")


@fonctionnel("TF-14", 7, "Ouvrir la page Notifications et l'alerte concernée, en analyste",
             "Alerte, canal, adresse, message et état d'envoi sont consultables")
def test_tracabilite(demo, constater):
    n = lister(demo.conn, limite=1)[0]
    page = demo.lire("/notifications")
    assert f"/alertes/{n['alerte_id']}#notification" in page and n["adresse"] in page
    page = demo.lire(f"/alertes/{n['alerte_id']}")
    section = re.search(r'id="notification">.*?</section>', page, re.S)[0]
    assert all(t in section for t in ("Envoyée", "simulation", n["adresse"], "fraude confirmée"))
    constater("État « Envoyée », canal « simulation », adresse et message affichés")


@fonctionnel("TF-15", 7, "Envoyer un email à la boîte de test, couper le serveur, puis relancer",
             "Email reçu par la boîte de test seulement ; l'échec est tracé, puis corrigé")
def test_email_de_test(vide, constater):
    serveur = ServeurTest()
    try:
        vide.smtp = serveur.reglages
        vide.virer("C7001", "C7002")
        assert [m["To"] for m in serveur.recus] == [BOITE]
        serveur.arreter()
        vide.virer("C7003", "C7004")
        echec = lister(vide.conn, limite=1)[0]
        assert (echec["statut"], echec["tentatives"]) == ("ECHEC", 1)
        assert echec["erreur"] in vide.lire("/notifications")
        serveur = ServeurTest()
        vide.smtp = serveur.reglages
        vide.admin.envoyer("/notifications/envoyer", id=str(echec["id"]))
        assert [m["To"] for m in serveur.recus] == [BOITE]
        relance = lister(vide.conn, limite=1)[0]
        assert (relance["statut"], relance["tentatives"]) == ("ENVOYEE", 2)
    finally:
        serveur.arreter()
    constater("Email reçu ; échec « serveur injoignable » tracé ; envoyé à la 2e tentative")
