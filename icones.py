"""Icônes de l'interface, dessinées en SVG dans la page (aucun fichier externe)."""
from markupsafe import Markup

TRACES = {
    "banque": "M3 10 12 4l9 6H3zM5 10v8M10 10v8M14 10v8M19 10v8M3 20h18",
    "tableau": "M4 4h7v9H4zM13 4h7v5h-7zM13 11h7v9h-7zM4 15h7v5H4z",
    "transactions": "M4 8h14l-4-4M20 16H6l4 4",
    "alerte": "M12 3 2 20h20L12 3zM12 10v4M12 17v.5",
    "cloche": "M6 16V11a6 6 0 0 1 12 0v5l2 2H4l2-2zM10 21h4",
    "reglages": "M4 7h9M17 7h3M15 5v4M4 17h3M11 17h9M9 15v4",
    "utilisateur": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 4-6 8-6s8 2 8 6",
    "utilisateurs": "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 20c0-4 3-6 7-6s7 2 7 6"
                    "M16 4a4 4 0 0 1 0 7M18 14c3 1 4 3 4 6",
    "journal": "M6 3h12v18H6zM9 8h6M9 12h6M9 16h4",
    "cle": "M8 15a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 11h9M18 11v4",
    "sortie": "M10 4H4v16h6M9 12h11M16 8l4 4-4 4",
    "recherche": "M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM15 15l6 6",
    "jauge": "M4 18a9 9 0 1 1 16 0M12 14l4-5",
    "facteurs": "M4 6h16M4 12h10M4 18h6",
    "horloge": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
    "reseau": "M12 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM5 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"
              "M19 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM11 8l-5 8M13 8l5 8",
    "valide": "M5 13l4 4L19 7",
    "croix": "M6 6l12 12M18 6 6 18",
    "bulle": "M4 4h16v12H10l-5 4v-4H4zM8 8.5h8M8 11.5h5",
    "lettre": "M3 6h18v12H3zM3 7l9 7 9-7",
    "import": "M12 3v12M7 10l5 5 5-5M4 20h16",
    "plus": "M12 5v14M5 12h14",
}


def icone(nom):
    return Markup('<svg class="icone" viewBox="0 0 24 24" aria-hidden="true"><path d="{}"/></svg>'
                  ).format(TRACES[nom])
