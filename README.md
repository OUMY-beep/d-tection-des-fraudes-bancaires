# PFA 2026 - Détection de fraude (PaySim)

Détection de transactions mobiles frauduleuses par apprentissage supervisé.

## Installation

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python explorer_paysim.py
```

`paysim.csv` (~490 Mo) n'est pas versionné : placer le fichier à la racine du projet.

## Conception

| Élément | Source | Image |
|---|---|---|
| Cas d'utilisation | `conception/cas_utilisation.puml` | `conception/cas_utilisation.png` |
| Diagramme de classes | `conception/classes.puml` | `conception/classes.png` |
| Schéma de la base | `conception/schema_base.puml`, `sql/schema.sql` | `conception/schema_base.png` |

Les fichiers `.puml` se modifient et s'exportent avec [PlantUML](https://plantuml.com).
