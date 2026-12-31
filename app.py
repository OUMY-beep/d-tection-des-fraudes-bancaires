"""Application web : tableau de bord, transactions, alertes et administration.

Usage : python app.py [--base fraude.db] [--port 5000]

Créer d'abord un administrateur avec utilisateurs.py. L'application n'écoute que sur
cet ordinateur ; la mettre en ligne demanderait HTTPS et un serveur de production.
"""
import argparse
import hashlib
import hmac
import os
import secrets
import tempfile
from datetime import timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, current_app, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from werkzeug.utils import secure_filename

import bareme
import notifications as courrier
import utilisateurs as comptes
from assistant import (QUESTION_MAX, AssistantIndisponible, client_openrouter,
                       mettre_en_forme, repondre)
from figures import evolution, profil, sous_graphe
from icones import icone
from importer_csv import (BASE, REJETS, TYPES, DejaImporte, ImportRefuse, chemin_rejets,
                          importer, ouvrir_base)
from journal import ACTIONS, lire_journal, noter
from moteur import (analyser, commenter, compter_alertes, expliquer, historique,
                    lister_alertes, traiter)
from motifs import nombre
from tableau_de_bord import (LIBELLES, alertes_voisines, compter_niveaux, lire_modeles,
                             lire_niveaux, niveau_de, resumer)
from transactions import (SaisieInvalide, alertes_de, lire_transaction, lister_transactions,
                          soumettre)
from utilisateurs import ActionRefusee

STATUTS = {"NOUVELLE": "Nouvelle", "EN_COURS": "En cours d'analyse",
           "CONFIRMEE": "Fraude confirmée", "REJETEE": "Rejetée", "CLOTUREE": "Clôturée"}
# Choix du filtre de la liste : A_TRAITER réunit les alertes sans décision.
FILTRES_STATUT = {"A_TRAITER": "À traiter", **STATUTS}
MESSAGES_STATUT = {"EN_COURS": "Alerte prise en charge", "CONFIRMEE": "Décision enregistrée",
                   "REJETEE": "Décision enregistrée", "CLOTUREE": "Alerte clôturée"}
PAR_PAGE = 50
TAILLE_CSV = 20  # Mo, environ 200 000 lignes
TYPES_TRIES = sorted(TYPES)
SUGGESTIONS = ("Quelles alertes faut-il traiter en premier ?",
               "Explique-moi la règle du compte mule.",
               "Combien d'alertes restent à traiter, par type ?")
DISCUSSIONS_MAX = 100


def montant(x):
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def pourcent(x, decimales=1):
    return "" if x is None else f"{100 * x:.{decimales}f} %".replace(".", ",")


def lire_page():
    return min(max(request.args.get("page", 1, type=int), 1), 1_000_000)


def base():
    """Une connexion SQLite par requête, fermée à la fin."""
    if "conn" not in g:
        g.conn = ouvrir_base(current_app.config["BASE"])
    return g.conn


def marque(utilisateur):
    """Change avec le mot de passe : les sessions ouvertes avec l'ancien sont fermées."""
    return hashlib.sha256(utilisateur.mot_de_passe_hash.encode()).hexdigest()


def ouvrir_session(utilisateur):
    session.clear()
    session.permanent = True
    session["id"] = utilisateur.id
    session["marque"] = marque(utilisateur)


def niveaux():
    """Seuils du barème actif, lus une fois par requête."""
    if "niveaux" not in g:
        g.niveaux = lire_niveaux(base())
    return g.niveaux


def jeton_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def reserve(role):
    """Réserve une page à un rôle ; chaque refus est inscrit au journal."""
    def decorer(vue):
        @wraps(vue)
        def protegee(*args, **kwargs):
            if g.utilisateur.role != role:
                with base() as conn:
                    noter(conn, "ACCES_REFUSE", g.utilisateur.id,
                          details=f"{request.method} {request.path}"[:200])
                abort(403)
            return vue(*args, **kwargs)
        return protegee
    return decorer


def creer_app(chemin_base=BASE, dossier_rejets=REJETS, client=None,
              lire_smtp=lambda: None):
    """client : remplace OpenRouter, pour les tests et la démonstration.

    lire_smtp : donne le serveur d'envoi ; par défaut aucun, donc l'envoi est simulé.
    """
    app = Flask(__name__)
    app.config.update(
        BASE=chemin_base,
        REJETS=dossier_rejets,
        # Sans CLE_SESSION, la clé change à chaque démarrage : il faut alors se reconnecter.
        SECRET_KEY=os.environ.get("CLE_SESSION") or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),  # d'inactivité
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    discussions = {}  # en mémoire : perdues au redémarrage, comme les sessions
    app.jinja_env.globals.update(jeton_csrf=jeton_csrf, icone=icone)
    app.jinja_env.filters.update(nombre=nombre, montant=montant, pourcent=pourcent,
                                 libelle=lambda t: LIBELLES.get(t, t),
                                 niveau=lambda score: niveau_de(score, niveaux()),
                                 statut=lambda s: STATUTS.get(s, s))

    @app.context_processor
    def menu():
        """Nombre d'alertes à traiter, affiché dans le menu de l'analyste."""
        u = g.get("utilisateur")
        return {"niveaux": compter_niveaux(base()) if u and u.role == "ANALYSTE" else [],
                "envois_en_echec": courrier.compter(base())["ECHEC"]
                if u and u.role == "ADMIN" else 0}

    @app.teardown_appcontext
    def fermer(_):
        conn = g.pop("conn", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def controler():
        """Toute page demande une connexion, sauf l'écran de connexion et le style."""
        g.utilisateur = None
        if request.endpoint == "static":
            return None
        if "id" in session:
            # Relu à chaque requête : une désactivation ou un nouveau rôle agit aussitôt.
            u = comptes.lire_utilisateur(base(), session["id"])
            if u and u.actif and hmac.compare_digest(session["marque"], marque(u)):
                g.utilisateur = u
            else:
                session.clear()
        if g.utilisateur is None and request.endpoint != "connexion":
            return redirect(url_for("connexion"))
        if request.endpoint == "importer_fichier" and g.utilisateur.role == "ANALYSTE":
            request.max_content_length = TAILLE_CSV * 1024 * 1024
        if request.method == "POST":
            recu = request.form.get("csrf", "").encode()
            if not hmac.compare_digest(recu, session.get("csrf", "").encode()) or not recu:
                abort(400)
        return None

    @app.after_request
    def proteger(reponse):
        reponse.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        reponse.headers["X-Content-Type-Options"] = "nosniff"
        if request.endpoint != "static":
            reponse.headers["Cache-Control"] = "no-store"
        return reponse

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def erreur(e):
        messages = {400: "Formulaire expiré ou invalide. Recharge la page et recommence.",
                    403: "Accès refusé : ton rôle ne permet pas cette action.",
                    404: "Page introuvable.",
                    413: f"Envoi trop lourd : {TAILLE_CSV} Mo maximum pour un fichier CSV."}
        return render_template("erreur.html", message=messages[e.code]), e.code

    @app.route("/connexion", methods=["GET", "POST"])
    def connexion():
        if g.utilisateur:
            return redirect(url_for("accueil"))
        if request.method == "POST":
            u = comptes.se_connecter(base(), request.form.get("email", ""),
                                     request.form.get("mot_de_passe", ""))
            if u:
                ouvrir_session(u)
                return redirect(url_for("accueil"))
            # Même message dans tous les cas, pour ne pas révéler si un email existe.
            flash("Email ou mot de passe incorrect", "erreur")
            return render_template("connexion.html", echecs=comptes.MAX_ECHECS,
                                   blocage=comptes.BLOCAGE), 401
        return render_template("connexion.html")

    @app.post("/deconnexion")
    def deconnexion():
        with base() as conn:
            noter(conn, "DECONNEXION", g.utilisateur.id, g.utilisateur.id)
        session.clear()
        return redirect(url_for("connexion"))

    @app.get("/")
    def accueil():
        """Tableau de bord, commun aux deux rôles ; le détail des alertes reste à l'analyste."""
        analyste = g.utilisateur.role == "ANALYSTE"
        return render_template(
            "tableau_de_bord.html", r=resumer(base()),
            prioritaires=lister_alertes(base(), statut="A_TRAITER", limite=5) if analyste else [])

    @app.get("/notifications")
    def notifications():
        """L'analyste consulte les envois ; l'administrateur les suit sans voir les comptes."""
        statut = request.args.get("statut")
        statut = statut if statut in courrier.ETATS else None
        page = lire_page()
        lignes = courrier.lister(base(), statut, limite=PAR_PAGE + 1, debut=(page - 1) * PAR_PAGE)
        return render_template(
            "notifications.html", notifications=lignes[:PAR_PAGE], page=page,
            suite=len(lignes) > PAR_PAGE, etats=courrier.ETATS, canaux=courrier.CANAUX,
            statut_choisi=statut, minimum=courrier.score_minimum(base()), lot=courrier.LOT,
            email=lire_smtp() is not None, totaux=courrier.compter(base()))

    @app.route("/mot-de-passe", methods=["GET", "POST"])
    def mot_de_passe():
        if request.method == "POST":
            nouveau = request.form.get("nouveau", "")
            try:
                if nouveau != request.form.get("confirmation"):
                    raise ActionRefusee("les deux saisies sont différentes")
                comptes.changer_mot_de_passe(base(), g.utilisateur,
                                             request.form.get("ancien", ""), nouveau)
            except ActionRefusee as e:
                flash(f"Refusé : {e}", "erreur")
            else:
                ouvrir_session(comptes.lire_utilisateur(base(), g.utilisateur.id))
                flash("Mot de passe changé")
            return redirect(url_for("mot_de_passe"))
        return render_template("mot_de_passe.html", minimum=comptes.LONGUEUR_MIN)

    # --- Analyste

    @app.get("/transactions")
    @reserve("ANALYSTE")
    def transactions():
        type_ = request.args.get("type")
        type_ = type_ if type_ in TYPES else None
        compte = request.args.get("compte", "").strip().upper()
        signalees, page = request.args.get("signalees") == "1", lire_page()
        lignes = lister_transactions(base(), type_, compte, signalees, PAR_PAGE + 1,
                                     (page - 1) * PAR_PAGE)
        return render_template("transactions.html", transactions=lignes[:PAR_PAGE],
                               types=TYPES_TRIES, type_=type_, compte=compte,
                               signalees=signalees, page=page, suite=len(lignes) > PAR_PAGE)

    @app.get("/transactions/<int:id_>")
    @reserve("ANALYSTE")
    def transaction(id_):
        t = lire_transaction(base(), id_)
        if t is None:
            abort(404)
        return render_template("transaction.html", t=t, alertes=alertes_de(base(), id_))

    @app.get("/comptes/<numero>")
    @reserve("ANALYSTE")
    def compte(numero):
        du, au = request.args.get("du", type=int), request.args.get("au", type=int)
        if du is not None and au is not None and du > au:
            flash("Période ignorée : le début est après la fin", "erreur")
            du = au = None
        c = evolution(base(), numero, du, au)
        if c is None:
            abort(404)
        return render_template("compte.html", c=c)

    @app.route("/transactions/nouvelle", methods=["GET", "POST"])
    @reserve("ANALYSTE")
    def nouvelle_transaction():
        if request.method == "POST":
            try:
                id_ = soumettre(base(), g.utilisateur.id, request.form)
            except SaisieInvalide as e:
                return render_template("nouvelle_transaction.html", types=TYPES_TRIES,
                                       saisie=request.form, erreurs=e.erreurs), 400
            courrier.envoyer(base(), lire_smtp())
            flash("Transaction enregistrée et analysée")
            return redirect(url_for("transaction", id_=id_))
        dernier = base().execute("SELECT COALESCE(MAX(step), 1) FROM transactions").fetchone()[0]
        return render_template("nouvelle_transaction.html", types=TYPES_TRIES,
                               saisie={"step": dernier, "type": "TRANSFER"})

    @app.route("/transactions/import", methods=["GET", "POST"])
    @reserve("ANALYSTE")
    def importer_fichier():
        if request.method == "GET":
            return render_template("importer.html", taille=TAILLE_CSV)
        envoi = request.files.get("fichier")
        if not envoi or not envoi.filename:
            flash("Refusé : aucun fichier choisi", "erreur")
            return render_template("importer.html", taille=TAILLE_CSV), 400
        nom = secure_filename(envoi.filename)[-80:] or "import.csv"
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / nom
            envoi.save(fichier)
            try:
                resultat = importer(base(), fichier, current_app.config["REJETS"])
            except DejaImporte:
                resultat = None  # l'analyse est relancée : elle a pu être interrompue
            except ImportRefuse as e:
                flash(f"Import refusé : {e}", "erreur")
                return render_template("importer.html", taille=TAILLE_CSV), 400
        if resultat:
            with base() as conn:
                noter(conn, "IMPORT_CSV", g.utilisateur.id,
                      details=f"{nom} : {resultat.valides} lignes, {resultat.rejetees} rejetées")
        bilan = analyser(base())
        courrier.envoyer(base(), lire_smtp())
        return render_template("importer.html", taille=TAILLE_CSV, resultat=resultat, bilan=bilan)

    @app.get("/imports/<int:id_>/rejets")
    @reserve("ANALYSTE")
    def rejets(id_):
        ligne = base().execute("SELECT nom_fichier, empreinte FROM imports WHERE id = ?",
                               (id_,)).fetchone()
        if ligne is None:
            abort(404)
        rapport = chemin_rejets(*ligne, current_app.config["REJETS"]).resolve()
        if not rapport.is_file():
            abort(404)
        return send_file(rapport, as_attachment=True)

    @app.get("/alertes")
    @reserve("ANALYSTE")
    def alertes():
        statut = request.args.get("statut", "A_TRAITER")
        statut = statut if statut in FILTRES_STATUT else None
        compte = request.args.get("compte", "").strip().upper()
        type_ = request.args.get("type")
        type_ = type_ if type_ in LIBELLES else None
        niveau = request.args.get("niveau")
        niveau = niveau if niveau in {c for c, _, _ in niveaux()} else None
        page = lire_page()
        criteres = {"type_": type_, "compte": compte or None, "statut": statut, "niveau": niveau}
        total = compter_alertes(base(), **criteres)
        return render_template("alertes.html", statuts=FILTRES_STATUT, statut=statut, compte=compte,
                               types=LIBELLES, type_=type_, total=total, page=page,
                               tous_niveaux=niveaux(), niveau=niveau,
                               alertes=lister_alertes(base(), **criteres, limite=PAR_PAGE,
                                                      debut=(page - 1) * PAR_PAGE),
                               suite=total > page * PAR_PAGE)

    @app.get("/alertes/<int:id_>")
    @reserve("ANALYSTE")
    def alerte(id_):
        ligne = base().execute("SELECT id, type, compte, step, score, statut, explication, "
                               "probabilite, bareme_id FROM alertes WHERE id = ?",
                               (id_,)).fetchone()
        if ligne is None:
            abort(404)
        transactions = base().execute(
            """SELECT t.id, t.step, t.type, t.montant, t.compte_orig, t.compte_dest
               FROM transactions AS t JOIN alerte_transactions AS l ON l.transaction_id = t.id
               WHERE l.alerte_id = ? ORDER BY t.step, t.id""", (id_,)).fetchall()
        # Transaction détaillée : celle choisie, sinon la plus suspecte, sinon la plus grosse.
        choisie = request.args.get("transaction", type=int)
        if choisie not in {t[0] for t in transactions}:
            choisie = base().execute(
                """SELECT t.id FROM transactions AS t
                   JOIN alerte_transactions AS l ON l.transaction_id = t.id
                   LEFT JOIN modeles AS m ON m.actif = 1
                   LEFT JOIN predictions AS p ON p.transaction_id = t.id AND p.modele_id = m.id
                   WHERE l.alerte_id = ?
                   ORDER BY COALESCE(p.fraude_predite, 0) DESC, t.montant DESC, t.id LIMIT 1""",
                (id_,)).fetchone()
            choisie = choisie and choisie[0]
        evenements = historique(base(), id_)

        def dernier(*types):
            """Dernier événement de ces types : qui, quand, avec quel commentaire."""
            return next((e for e in reversed(evenements) if e[1] in types), None)

        return render_template("alerte.html", a=ligne, transactions=transactions,
                               t=lire_transaction(base(), choisie), niveau=niveau_de(ligne[4], niveaux()),
                               signaux=expliquer(base(), id_, ligne[1]),
                               profil=profil(base(), ligne[2]),
                               voisines=alertes_voisines(base(), ligne[4], ligne[3], id_),
                               graphe=sous_graphe(base(), id_),
                               notification=courrier.lister(base(), alerte_id=id_),
                               etats=courrier.ETATS, canaux=courrier.CANAUX,
                               historique=evenements, decision=dernier("CONFIRMEE", "REJETEE"),
                               prise=dernier("EN_COURS"), cloture=dernier("CLOTUREE"))

    @app.post("/alertes/<int:id_>/decision")
    @reserve("ANALYSTE")
    def decider(id_):
        """Change le statut : prise en charge, décision ou clôture."""
        statut = request.form.get("statut") or request.form.get("decision")
        try:
            traiter(base(), id_, g.utilisateur.id, statut,
                    request.form.get("commentaire", "").strip() or None)
            flash(MESSAGES_STATUT[statut])
        except ActionRefusee as e:
            flash(f"Refusé : {e}", "erreur")
        return redirect(url_for("alerte", id_=id_))

    @app.post("/alertes/<int:id_>/commentaire")
    @reserve("ANALYSTE")
    def commenter_alerte(id_):
        try:
            commenter(base(), id_, g.utilisateur.id, request.form.get("commentaire"))
            flash("Commentaire ajouté")
        except ActionRefusee as e:
            flash(f"Refusé : {e}", "erreur")
        return redirect(url_for("alerte", id_=id_) + "#historique")

    def discussion():
        """Échanges (question, réponse) de la session en cours."""
        return discussions.get(session.get("discussion"), [])

    def page_assistant(question="", code=200):
        echanges = [(q, mettre_en_forme(base(), r, url_for)) for q, r in discussion()]
        return render_template(
            "assistant.html", pret=client or client_openrouter(), echanges=echanges,
            question=question, suggestions=SUGGESTIONS, maximum=QUESTION_MAX), code

    @app.route("/assistant", methods=["GET", "POST"])
    @reserve("ANALYSTE")
    def assistant():
        if request.method == "GET":
            return page_assistant(request.args.get("question", "")[:QUESTION_MAX])
        question = request.form.get("question", "").strip()
        if not 0 < len(question) <= QUESTION_MAX:
            flash(f"Refusé : la question doit avoir de 1 à {QUESTION_MAX} caractères", "erreur")
            return page_assistant(question[:QUESTION_MAX], 400)
        modele = client or client_openrouter()
        if modele is None:
            return page_assistant(question, 503)
        outils = []
        try:
            reponse = repondre(base(), modele, discussion(), question, outils)
        except AssistantIndisponible as e:
            flash(str(e), "erreur")
            return page_assistant(question, 502)
        finally:
            # Trace de ce qui a été consulté, sans le texte de la question.
            with base() as conn:
                noter(conn, "QUESTION_ASSISTANT", g.utilisateur.id,
                      details="outils : " + (", ".join(dict.fromkeys(outils)) or "aucun"))
        cle = session.setdefault("discussion", secrets.token_urlsafe(16))
        discussions[cle] = [*discussions.pop(cle, []), (question, reponse)][-50:]
        while len(discussions) > DISCUSSIONS_MAX:
            discussions.pop(next(iter(discussions)))  # la plus ancienne
        return redirect(url_for("assistant"))

    @app.post("/assistant/effacer")
    @reserve("ANALYSTE")
    def effacer_discussion():
        discussions.pop(session.pop("discussion", None), None)
        return redirect(url_for("assistant"))

    # --- Administrateur

    @app.post("/notifications/envoyer")
    @reserve("ADMIN")
    def relancer_notifications():
        """Une notification (champ id), ou toutes celles qui restent."""
        choisie = request.form.get("id", type=int)
        ids = {choisie} if choisie else {i for (i,) in base().execute(
            "SELECT id FROM notifications WHERE statut <> 'ENVOYEE'")}
        envoyees, echecs = courrier.envoyer(base(), lire_smtp(), ids)
        with base() as conn:
            noter(conn, "ENVOI_NOTIFICATIONS", g.utilisateur.id,
                  details=f"{envoyees} envoyées, {echecs} en échec")
        flash(f"{envoyees} envoyées, {echecs} en échec", "erreur" if echecs else "message")
        return redirect(url_for("notifications"))

    @app.get("/administration")
    @reserve("ADMIN")
    def administration():
        imports = base().execute(
            """SELECT id, nom_fichier, date_import, lignes_valides, lignes_rejetees
               FROM imports ORDER BY id DESC LIMIT 10""").fetchall()
        actuel = bareme.lire(base())
        return render_template("administration.html", modeles=lire_modeles(base()),
                               bareme=actuel, provenance=bareme.provenance(base(), actuel),
                               versions=bareme.versions(base()),
                               suggestions=bareme.suggerer(base(), actuel),
                               fiables=bareme.DECISIONS_FIABLES, a_priori=bareme.A_PRIORI,
                               imports=imports)

    @app.post("/administration/bareme")
    @reserve("ADMIN")
    def changer_bareme():
        f = request.form
        try:
            poids = {r: float(f.get(f"poids_{r}", "").replace(",", ".")) / 100
                     for r in bareme.REGLES}
            seuils = int(f.get("seuil_eleve", "")), int(f.get("seuil_moyen", ""))
        except ValueError:
            flash("Refusé : poids et seuils doivent être des nombres", "erreur")
            return redirect(url_for("administration"))
        try:
            id_ = bareme.creer(base(), g.utilisateur.id, poids, *seuils, f.get("motif", ""))
            flash(f"Barème n° {id_} activé : il vaut pour les scores calculés à partir de "
                  "maintenant ; les seuils s'appliquent tout de suite")
        except bareme.BaremeInvalide as e:
            flash(f"Refusé : {e}", "erreur")
        return redirect(url_for("administration"))

    @app.route("/utilisateurs", methods=["GET", "POST"])
    @reserve("ADMIN")
    def utilisateurs():
        if request.method == "POST":
            f = request.form
            try:
                comptes.creer_utilisateur(base(), f.get("nom", ""), f.get("email", ""),
                                          f.get("mot_de_passe", ""), f.get("role"),
                                          g.utilisateur.id)
                flash("Utilisateur créé")
            except ActionRefusee as e:
                flash(f"Refusé : {e}", "erreur")
            return redirect(url_for("utilisateurs"))
        return render_template("utilisateurs.html", roles=comptes.ROLES,
                               minimum=comptes.LONGUEUR_MIN,
                               utilisateurs=comptes.lister_utilisateurs(base()))

    @app.post("/utilisateurs/<int:id_>/<action>")
    @reserve("ADMIN")
    def modifier_utilisateur(id_, action):
        auteur = g.utilisateur.id
        try:
            if action in ("activer", "desactiver"):
                comptes.changer_etat(base(), auteur, id_, action == "activer")
            elif action == "role":
                comptes.changer_role(base(), auteur, id_, request.form.get("role"))
            elif action == "mot-de-passe":
                comptes.reinitialiser_mot_de_passe(base(), auteur, id_,
                                                   request.form.get("mot_de_passe", ""))
            else:
                abort(404)
            flash("Modification enregistrée")
        except ActionRefusee as e:
            flash(f"Refusé : {e}", "erreur")
        return redirect(url_for("utilisateurs"))

    @app.get("/journal")
    @reserve("ADMIN")
    def journal():
        action = request.args.get("action")
        action = action if action in ACTIONS else None
        qui = request.args.get("utilisateur", type=int)
        page = lire_page()
        lignes = lire_journal(base(), action, qui, PAR_PAGE + 1, (page - 1) * PAR_PAGE)
        return render_template("journal.html", lignes=lignes[:PAR_PAGE], actions=ACTIONS,
                               action=action, qui=qui, page=page,
                               suite=len(lignes) > PAR_PAGE,
                               utilisateurs=comptes.lister_utilisateurs(base()))

    return app


def main():
    p = argparse.ArgumentParser(description="Lance l'application web.")
    p.add_argument("--base", type=Path, default=BASE)
    p.add_argument("--port", type=int, default=5000)
    args = p.parse_args()
    conn = ouvrir_base(args.base)
    if not comptes.lister_utilisateurs(conn):
        print('Aucun utilisateur : python utilisateurs.py creer-admin --nom "..." --email ...')
    conn.close()
    creer_app(args.base.resolve(), lire_smtp=courrier.lire_smtp).run(host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
