"""Figures des pages : sous-graphe d'une alerte et évolution d'un compte.

Ce module calcule seulement des positions ; les gabarits HTML dessinent en SVG.
"""
from collections import Counter, defaultdict
from math import cos, hypot, pi, sin
from statistics import median

from motifs import nombre

LARGEUR = 860
ARCS_MAX = 30      # au-delà, seuls les plus gros flux de l'alerte sont dessinés
VOISINS_MAX = 10   # autres flux des mêmes comptes, donnés comme contexte
OPERATIONS_MAX = 60


# --- Sous-graphe d'une alerte

def sous_graphe(conn, alerte_id):
    """Comptes et flux de l'alerte, avec les autres flux de ces comptes en contexte.

    Un circuit est placé en cercle ; sinon l'argent se lit de gauche à droite.
    """
    operations = conn.execute(
        """SELECT t.step, t.montant, t.compte_orig, t.compte_dest
           FROM transactions AS t JOIN alerte_transactions AS l ON l.transaction_id = t.id
           WHERE l.alerte_id = ? ORDER BY t.step, t.id""", (alerte_id,)).fetchall()
    if not operations:
        return None
    flux = {}  # (émetteur, destinataire) -> [nombre, total, première heure], dans l'ordre du temps
    for step, montant, orig, dest in operations:
        f = flux.setdefault((orig, dest), [0, 0.0, step])
        f[0] += 1
        f[1] += montant
    compte = conn.execute("SELECT compte FROM alertes WHERE id = ?", (alerte_id,)).fetchone()[0]
    if _est_boucle(list(flux)):
        return _dessiner(_en_cercle(list(flux)), flux, {}, compte, 0)

    gardes = set(sorted(flux, key=lambda k: -flux[k][1])[:ARCS_MAX])
    caches = len(flux) - len(gardes)
    flux = {k: f for k, f in flux.items() if k in gardes}
    comptes = list({c: None for k in flux for c in k})
    marques = ",".join("?" * len(comptes))
    autres = conn.execute(
        f"""SELECT compte_orig, compte_dest, COUNT(*), SUM(montant), MIN(step)
            FROM transactions
            WHERE (compte_orig IN ({marques}) OR compte_dest IN ({marques}))
              AND id NOT IN (SELECT transaction_id FROM alerte_transactions WHERE alerte_id = ?)
            GROUP BY compte_orig, compte_dest ORDER BY SUM(montant) DESC""",
        [*comptes, *comptes, alerte_id]).fetchall()
    # Une paire déjà dessinée n'est pas répétée.
    autres = [a for a in autres if (a[0], a[1]) not in flux]
    caches += max(0, len(autres) - VOISINS_MAX)
    contexte = {(o, d): [n, total, step] for o, d, n, total, step in autres[:VOISINS_MAX]}
    return _dessiner(_en_colonnes([*flux, *contexte]), flux, contexte, compte, caches)


def _est_boucle(arcs):
    return len(arcs) >= 3 and all(a[1] == arcs[(i + 1) % len(arcs)][0]
                                  for i, a in enumerate(arcs)) \
        and len({a[0] for a in arcs}) == len(arcs)


def _en_cercle(arcs, rayon=115, hauteur=350):
    positions = {}
    for i, (compte, _) in enumerate(arcs):
        a = -pi / 2 + 2 * pi * i / len(arcs)
        ancre = "start" if cos(a) > 0.2 else "end" if cos(a) < -0.2 else "middle"
        positions[compte] = (LARGEUR / 2 + rayon * cos(a), hauteur / 2 + rayon * sin(a),
                             32 * cos(a), 32 * sin(a), ancre)
    return positions, hauteur


def _en_colonnes(arcs, ecart=46):
    """Un destinataire est placé à droite de son émetteur."""
    niveau = {}
    for orig, dest in arcs:
        if orig not in niveau:
            niveau[orig] = niveau[dest] - 1 if dest in niveau else 0
        niveau.setdefault(dest, niveau[orig] + 1)
    colonnes = defaultdict(list)
    for compte, n in niveau.items():
        colonnes[n].append(compte)
    hauteur = ecart * max(max(map(len, colonnes.values())), 2) + 30
    premier, dernier = min(colonnes), max(colonnes)
    positions = {}
    for n, comptes in colonnes.items():
        x = 140 + (LARGEUR - 280) * (n - premier) / (dernier - premier)
        texte = ((-26, 0, "end") if n == premier else (26, 0, "start") if n == dernier
                 else (0, -30, "middle"))
        for i, compte in enumerate(comptes):
            positions[compte] = (x, hauteur / 2 + ecart * (i - (len(comptes) - 1) / 2), *texte)
    return positions, hauteur


def _dessiner(placement, flux, contexte, compte, caches):
    positions, hauteur = placement
    tous = {**contexte, **flux}
    sortants, entrants = Counter(o for o, _ in tous), Counter(d for _, d in tous)
    cercle = _est_boucle(list(flux))
    arcs = []
    for (orig, dest), (n, total, step) in tous.items():
        (x1, y1), (x2, y2) = positions[orig][:2], positions[dest][:2]
        d = hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / d, (y2 - y1) / d
        ancre = "middle"
        if (dest, orig) in tous:  # aller et retour : deux flèches côte à côte
            x1, x2, y1, y2 = x1 - 6 * uy, x2 - 6 * uy, y1 + 6 * ux, y2 + 6 * ux
            part = 0.35
        else:  # le montant est écrit du côté où les flèches sont écartées
            ecart = entrants[dest] - sortants[orig]
            part = 0.3 if ecart > 0 else 0.7 if ecart < 0 else 0.5
        tx, ty = x1 + part * (x2 - x1), y1 + part * (y2 - y1)
        if cercle:  # à l'extérieur de la boucle
            tx, ty = tx + 14 * uy, ty - 14 * ux
            ancre = "start" if uy > 0.2 else "end" if uy < -0.2 else "middle"
        elif abs(uy) < 0.1:
            ty -= 10
        arcs.append({
            "ligne": [round(v, 1) for v in (x1 + 22 * ux, y1 + 22 * uy,
                                            x2 - 22 * ux, y2 - 22 * uy)],
            "texte": (round(tx, 1), round(ty, 1)), "ancre": ancre,
            "libelle": f"{nombre(total)} (h {step})" if n == 1 else f"{n} fois, {nombre(total)}",
            "contexte": (orig, dest) in contexte})
    dans_alerte = {c for k in flux for c in k}
    sommets = [{"compte": c, "point": (round(x, 1), round(y, 1)),
                "texte": (round(x + dx, 1), round(y + dy, 1)), "ancre": ancre,
                "principal": c == compte, "contexte": c not in dans_alerte}
               for c, (x, y, dx, dy, ancre) in positions.items()]
    return {"largeur": LARGEUR, "hauteur": hauteur, "sommets": sommets, "arcs": arcs,
            "contexte": bool(contexte), "caches": caches}


# --- Évolution d'un compte

def profil(conn, numero):
    """Quelques repères sur l'activité d'un compte."""
    emis = [m for (m,) in conn.execute(
        "SELECT montant FROM transactions WHERE compte_orig = ?", (numero,))]
    total, relations = conn.execute(
        """SELECT COUNT(*), COUNT(DISTINCT CASE WHEN compte_orig = :c THEN compte_dest
                                            ELSE compte_orig END)
           FROM transactions WHERE compte_orig = :c OR compte_dest = :c""",
        {"c": numero}).fetchone()
    return {"median": median(emis) if emis else None, "maximum": max(emis, default=None),
            "total": total, "relations": relations}


def evolution(conn, numero, du=None, au=None):
    """Résumé, opérations et figures d'un compte, ou None s'il n'existe pas.

    du, au : période en heures simulées, bornes comprises ; par défaut, tout l'historique.
    """
    type_ = conn.execute("SELECT type FROM comptes WHERE numero = ?", (numero,)).fetchone()
    if type_ is None:
        return None
    lignes = conn.execute(
        """SELECT t.id, t.step, t.type, t.montant, t.compte_orig, t.compte_dest,
                  t.ancien_solde_orig, t.nouveau_solde_orig, t.ancien_solde_dest,
                  t.nouveau_solde_dest,
                  (SELECT MIN(l.alerte_id) FROM alerte_transactions AS l
                   WHERE l.transaction_id = t.id)
           FROM transactions AS t WHERE t.compte_orig = :c OR t.compte_dest = :c
           ORDER BY t.step, t.id""", {"c": numero}).fetchall()
    operations = []
    for id_, step, genre, montant, orig, dest, ao, no, ad, nd, alerte in lignes:
        emis = orig == numero
        # Un dépôt (CASH_IN) crédite celui qui le fait et débite l'agent en face.
        credit = emis == (genre == "CASH_IN")
        operations.append({
            "id": id_, "step": step, "type": genre, "montant": montant, "credit": credit,
            "emis": emis, "autre": dest if emis else orig,
            "avant": ao if emis else ad, "apres": no if emis else nd, "alerte": alerte})
    bornes = (operations[0]["step"], operations[-1]["step"]) if operations else None
    debut = du if du is not None else bornes[0] if bornes else 0
    fin = au if au is not None else bornes[1] if bornes else 0
    operations = [o for o in operations if debut <= o["step"] <= fin]
    emises = [o["montant"] for o in operations if o["emis"]]
    steps = [o["step"] for o in operations]
    marchand = type_[0] == "MARCHAND"  # PaySim ne suit pas leur solde
    montrees = operations[-OPERATIONS_MAX:]
    return {
        "numero": numero, "marchand": marchand, "total": len(operations), "operations": montrees,
        "solde": operations[-1]["apres"] if operations and not marchand else None,
        "recu": sum(o["montant"] for o in operations if o["credit"]),
        "sorti": sum(o["montant"] for o in operations if not o["credit"]),
        "median": median(emises) if emises else None,
        "du": du, "au": au, "bornes": bornes,
        "par_jour": 24 * len(operations) / max(24, fin - debut + 1),
        "delai": median(b - a for a, b in zip(steps, steps[1:])) if len(steps) > 1 else None,
        "beneficiaires": len({o["autre"] for o in operations if not o["credit"]}),
        "alertes": conn.execute(
            """SELECT DISTINCT a.id, a.type, a.score, a.statut, a.explication
               FROM alertes AS a JOIN alerte_transactions AS l ON l.alerte_id = a.id
               JOIN transactions AS t ON t.id = l.transaction_id
               WHERE :c IN (t.compte_orig, t.compte_dest) AND t.step BETWEEN :du AND :au
               ORDER BY a.score DESC, a.id""",
            {"c": numero, **{k: max(0, min(v, 10**9)) for k, v in (("du", debut), ("au", fin))}}
        ).fetchall(),
        "figure": _courbes(montrees, not marchand) if montrees else None}


def _courbes(operations, avec_solde, gauche=95, droite=15, h_solde=150, h_barres=190):
    """Une position par opération, dans l'ordre du temps : solde, puis montants."""
    n = len(operations)
    pas = (LARGEUR - gauche - droite) / n
    solde_max = max(max(o["avant"], o["apres"]) for o in operations) or 1
    montant_max = max(o["montant"] for o in operations) or 1
    hauts = max((o["montant"] for o in operations if o["credit"]), default=0)
    bas = max((o["montant"] for o in operations if not o["credit"]), default=0)
    utile = h_barres - 50  # place des étiquettes au-dessus et en dessous
    echelle = utile / ((hauts + bas) or 1)
    zero = 25 + hauts * echelle

    def y_solde(v):
        return round(20 + (h_solde - 30) * (1 - v / solde_max), 1)

    chemin, points, precedent, rupture = "", [], None, False
    for i, o in enumerate(operations):
        x = round(gauche + pas * (i + 0.5), 1)
        if precedent is None:
            chemin = f"M{gauche} {y_solde(o['avant'])}H{x}"
        elif abs(precedent - o["avant"]) <= 0.01:
            chemin += f"H{x}"
        else:  # une opération manque dans les données : la ligne est coupée
            chemin += f"M{x} {y_solde(o['avant'])}"
            rupture = True
        chemin += f"V{y_solde(o['apres'])}"
        precedent = o["apres"]
        largeur = min(pas - 2, 24)
        h = max(o["montant"] * echelle, 1)
        points.append({
            **o, "zone": round(gauche + pas * i, 1), "x": x, "y_solde": y_solde(o["apres"]),
            "bx": round(x - largeur / 2, 1), "bl": round(largeur, 1),
            "by": round(zero - h if o["credit"] else zero, 1), "bh": round(h, 1),
            "y_texte": round(zero - h - 7 if o["credit"] else zero + h + 14, 1),
            "etiquette": o["montant"] == montant_max or pas >= 70,
            "heure": i % max(1, -(-34 // max(int(pas), 1))) == 0})
    return {"largeur": LARGEUR, "gauche": gauche, "fin": LARGEUR - droite, "pas": round(pas, 1),
            "h_solde": h_solde, "h_barres": h_barres, "zero": round(zero, 1),
            "solde": chemin + f"H{LARGEUR - droite}" if avec_solde else None,
            "solde_max": solde_max, "y_max": y_solde(solde_max), "y_zero": y_solde(0),
            "points": points, "rupture": rupture and avec_solde}
