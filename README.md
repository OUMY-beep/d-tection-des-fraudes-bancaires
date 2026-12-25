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
| Séquence : authentification | `conception/sequence_authentification.puml` | `conception/sequence_authentification.png` |
| Séquence : soumettre une transaction | `conception/sequence_soumettre_transaction.puml` | `conception/sequence_soumettre_transaction.png` |
| Séquence : traiter une alerte | `conception/sequence_traiter_alerte.puml` | `conception/sequence_traiter_alerte.png` |
| Séquence : entraîner et activer un modèle | `conception/sequence_entrainer_modele.puml` | `conception/sequence_entrainer_modele.png` |
| Schéma de la base | `conception/schema_base.puml`, `sql/schema.sql` | `conception/schema_base.png` |

Les fichiers `.puml` se modifient et s'exportent avec [PlantUML](https://plantuml.com).

## Exploration et données de démonstration

```powershell
python graphiques_paysim.py   # graphiques/*.png
python generer_demo.py        # donnees/demo_paysim.csv
```

`donnees/demo_paysim.csv` contient 5 245 lignes : un échantillon de PaySim (4 900 normales,
50 fraudes) et 295 lignes simulées. La colonne `scenario` donne l'origine de chaque ligne et
`id_scenario` regroupe les opérations d'un même cas.

| Scénario (10 cas chacun) | Description |
|---|---|
| `compte_vide` | Tout le solde est viré puis retiré |
| `fractionnement` | Virements de moins de 10 000, rapprochés, vers un même compte |
| `compte_mule` | Plusieurs victimes alimentent un compte, vidé ensuite |
| `montant_inhabituel` | Très gros virement après de petits paiements (`historique_normal`) |
| `circuit` | L'argent passe par 3 à 5 comptes et revient au premier |

Ces scénarios sont artificiels et les fraudes sont surreprésentées : ce fichier sert à la
démonstration, pas à l'entraînement ni à l'évaluation du modèle.

## Import CSV et scénario 1

```powershell
python importer_csv.py donnees/demo_paysim.csv   # valide et enregistre dans fraude.db
python scenario1.py                              # import puis recherche des comptes vidés
python -m unittest discover tests                # tests
```

- **Validation :** une ligne invalide est écartée et listée avec sa raison dans `rejets/`. Un
  fichier sans les colonnes obligatoires est refusé en entier.
- **Correction :** corriger le rapport de rejets et l'importer seul. Réimporter tout le fichier
  corrigé enregistrerait les lignes valides une deuxième fois.
- **Double import :** un fichier au contenu identique est refusé.
- **Scénario 1 (compte vidé) :** un `TRANSFER` de tout le solde suivi, dans les 2 heures, d'un
  `CASH_OUT` du même montant par le destinataire. La recherche n'utilise pas l'étiquette de fraude.

## Modèles de détection

```powershell
python entrainer_modeles.py   # environ 1 minute ; nécessite paysim.csv
```

Produit `modeles/modele_fraude.joblib` (modèle, seuil, variables), `modeles/metriques.json` et
`graphiques/06_resultats_modeles.png`. Ne charger que des fichiers `.joblib` de confiance : leur
ouverture peut exécuter du code.

- **Variables** (`variables.py`) : seulement des informations connues avant la transaction. Les
  nouveaux soldes et l'heure sont exclus.
- **Découpage chronologique**, sur `TRANSFER` et `CASH_OUT` : entraînement (steps 1-323),
  validation (324-377), test (378-743).
- **Seuil et choix du modèle** : fixés sur la validation ; à égalité, le plus simple est retenu.

| Test (4 010 fraudes) | Précision | Rappel | AUC-PR |
|---|---|---|---|
| Règle simple : montant = solde | 100 % | 97,2 % | - |
| Régression logistique (retenue) | 100 % | 98,6 % | 0,997 |
| XGBoost | 100 % | 99,7 % | 0,999 |
| XGBoost sans le solde de l'émetteur | 98,1 % | 16,8 % | 0,434 |

**Limite :** dans PaySim, presque toutes les fraudes vident exactement le compte. Les modèles
apprennent surtout cette règle : ils ne détectent ni le fractionnement, ni le montant
inhabituel, ni le circuit parmi les scénarios injectés, et seulement le retrait final du compte mule.

## Règles de graphes et temporelles

```powershell
python importer_csv.py donnees/demo_paysim.csv   # si la base est vide
python detecteurs.py
```

| Détecteur | Nature | Règle (réglages en tête de `detecteurs.py`) |
|---|---|---|
| `compte_vide` | Temporelle | Solde entier viré, puis au moins 90 % retirés en 2 h par le destinataire |
| `fractionnement` | Temporelle | Au moins 5 virements de moins de 10 000 vers un même compte en 24 h |
| `compte_mule` | Graphe (convergence) | Au moins 4 émetteurs en 24 h, puis au moins 80 % des fonds ressortis |
| `montant_inhabituel` | Temporelle | Plus de 10 fois la médiane du compte (5 opérations passées minimum) |
| `circuit` | Graphe (cycle) | L'argent revient au départ en 24 h après 3 à 5 virements |

Les 50 cas injectés (10 par scénario) sont retrouvés, sans détection en trop. Ce résultat vérifie
que les règles fonctionnent, pas leur performance réelle : les seuils ont été choisis en
connaissant les scénarios. Sur le premier million de lignes de PaySim, les détecteurs ne signalent
rien, ni fausse alerte ni fraude : les comptes y sont presque tous utilisés une seule fois.

## Détection en une commande

```powershell
python detecter.py donnees/demo_paysim.csv
```

Valide et importe le CSV, applique le modèle et les 5 règles, puis crée les alertes motivées dans
`fraude.db`. Chaque motif donne les faits : comptes, montants et délais pour une règle, principales
raisons de la décision pour le modèle. Relancer la commande ne duplique rien.

## Score, alertes et historique

```powershell
python scenarios_2_et_5.py                 # démonstration, dans une base temporaire
python moteur.py analyser                  # note les transactions et crée les alertes
python moteur.py alertes --statut NOUVELLE # liste par priorité (--compte pour un compte)
python moteur.py historique 1              # journal d'une alerte
python moteur.py traiter 1 CONFIRMEE --email analyste@exemple.ma
```

- **Alerte :** un cas signalé par une règle, ou une transaction signalée par le modèle seul.
- **Score (0 à 100) :** `100 x (1 - (1 - règle) x (1 - modèle))`. Poids des règles : compte vidé
  et compte mule 0,80, circuit 0,70, fractionnement 0,60, montant inhabituel 0,50. Le modèle pèse
  0 sous son seuil, puis de 0,5 à 1. Le score donne une priorité, pas une probabilité.
- **Nouvelle analyse :** un cas connu n'est pas répété ; s'il s'étend, l'alerte ouverte est
  complétée. Si elle était déjà traitée, une nouvelle alerte est créée.
- **Décision :** réservée à un analyste actif, définitive et inscrite dans l'historique.

Une base créée avant cette étape doit être recréée : `ouvrir_base` le signale.
