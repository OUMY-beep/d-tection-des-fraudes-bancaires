# PFA 2026 - Détection de fraude (PaySim)

Application web qui importe des transactions, repère les cas suspects avec un modèle et sept règles
temporelles et de graphe, puis les présente à un analyste sous forme d'alertes expliquées. Un
assistant répond aux questions ; la décision reste humaine.

| Pour | Ouvrir |
|---|---|
| Lire le rapport complet | [rapport/latex/main.pdf](rapport/latex/main.pdf) (source LaTeX : `main.tex`, `images/`) |
| Lire la synthèse | [rapport/rapport.pdf](rapport/rapport.pdf) (source : `rapport.docx`) |
| Voir les résultats des tests | [tests/tableau_de_tests.md](tests/tableau_de_tests.md) |
| Préparer la soutenance | [rapport/repetition.md](rapport/repetition.md) |

## Démarrage rapide

Avec Python 3.12, dans PowerShell :

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python demonstration.py --preparer   # crée demo.db et affiche les identifiants
python app.py --base demo.db         # puis ouvrir http://127.0.0.1:5000
```

Se connecter en analyste, puis importer `donnees/demo_paysim.csv` depuis la page Transactions.
L'assistant demande une clé OpenRouter dans `.env` (modèle : `.env.example`) ; le reste fonctionne
sans Internet.

`python demonstration.py` vérifie toute la chaîne sur une base temporaire (`--simule` sans Internet).

`paysim.csv` (~490 Mo) n'est pas versionné. Il ne sert qu'à explorer les données et à réentraîner le
modèle : dans ce cas, le placer à la racine du projet.

## Organisation du code

| Rôle | Fichiers |
|---|---|
| Interface et droits | `app.py`, `templates/`, `static/`, `tableau_de_bord.py`, `transactions.py`, `figures.py`, `icones.py` |
| Comptes, journal, réglages | `utilisateurs.py`, `journal.py`, `reglages.py` |
| Import et base | `importer_csv.py`, `sql/` |
| Modèle | `variables.py`, `entrainer_modeles.py`, `motifs.py`, `modeles/` |
| Règles, score et alertes | `detecteurs.py`, `moteur.py`, `bareme.py` (poids et seuils versionnés), `detecter.py` |
| Assistant et notifications | `assistant.py`, `notifications.py` |
| Démonstrations | `demonstration.py`, `scenario*.py` |

## Conception

Sources et images dans `conception/` ; les `.puml` s'exportent avec [PlantUML](https://plantuml.com).

| Diagramme | Fichier |
|---|---|
| Architecture | [architecture](conception/architecture.png) |
| Cas d'utilisation | [cas_utilisation](conception/cas_utilisation.png) |
| Classes | [classes](conception/classes.png) |
| Activité : de la transaction à la décision | [activite_detection_alerte](conception/activite_detection_alerte.png) |
| Séquence : authentification | [sequence_authentification](conception/sequence_authentification.png) |
| Séquence : soumettre une transaction | [sequence_soumettre_transaction](conception/sequence_soumettre_transaction.png) |
| Séquence : traiter une alerte | [sequence_traiter_alerte](conception/sequence_traiter_alerte.png) |
| Séquence : interroger l'assistant | [sequence_interroger_assistant](conception/sequence_interroger_assistant.png) |
| Séquence : notifier le client | [sequence_notifier_client](conception/sequence_notifier_client.png) |
| Séquence : entraîner et activer un modèle | [sequence_entrainer_modele](conception/sequence_entrainer_modele.png) |
| Schéma de la base | [schema_base](conception/schema_base.png), `sql/` |

## Exploration et données de démonstration

```powershell
python explorer_paysim.py      # résumé des données
python graphiques_paysim.py   # graphiques/*.png
python generer_demo.py        # donnees/demo_paysim.csv
```

`donnees/demo_paysim.csv` contient 5 477 lignes : un échantillon de PaySim (4 900 normales,
50 fraudes) et 527 lignes simulées (70 cas, 10 par règle, avec leur historique). La colonne `scenario` donne l'origine de chaque ligne et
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
Le modèle retenu ne retrouve non plus aucune opération des cas de hausse d'activité et de nouveaux
partenaires, ajoutés après l'entraînement.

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
| `hausse_activite` | Temporelle | Au moins 5 opérations en 24 h, soit 4 fois le rythme quotidien des 7 jours précédents |
| `nouveaux_partenaires` | Graphe | Au moins 3 virements vers des comptes jamais payés en 24 h, 10 000 au total, après 5 opérations |

Les 70 cas injectés (10 par scénario) sont retrouvés, sans détection en trop. Ce résultat vérifie
que les règles fonctionnent, pas leur performance réelle : les seuils ont été choisis en
connaissant les scénarios. Sur le premier million de lignes de PaySim, les détecteurs ne signalent
rien, ni fausse alerte ni fraude : presque aucun compte n'y
émet et reçoit à la fois.

## Détection en une commande

```powershell
python detecter.py donnees/demo_paysim.csv
```

Valide et importe le CSV, applique le modèle et les 7 règles, puis crée les alertes motivées dans
`fraude.db`. Chaque motif donne les faits : comptes, montants et délais pour une règle, principales
raisons de la décision pour le modèle. Relancer la commande ne duplique rien.

## Score, alertes et historique

```powershell
python scenarios_2_et_5.py                 # démonstration, dans une base temporaire
python moteur.py analyser                  # note les transactions et crée les alertes
python moteur.py alertes --statut A_TRAITER # liste par priorité (--compte pour un compte)
python moteur.py historique 1              # journal d'une alerte
python moteur.py traiter 1 EN_COURS --email analyste@exemple.ma    # demande le mot de passe
python moteur.py traiter 1 CONFIRMEE --email analyste@exemple.ma --commentaire "..."
python moteur.py traiter 1 CLOTUREE --email analyste@exemple.ma
python moteur.py commenter 1 "Client appelé" --email analyste@exemple.ma
```

- **Alerte :** un cas signalé par une règle, ou une transaction signalée par le modèle seul.
- **Score (0 à 100) :** `100 x (1 - (1 - règle) x (1 - modèle))`. Poids des règles : compte vidé
  et compte mule 0,80, circuit 0,70, fractionnement et hausse d'activité 0,60, montant inhabituel
  et nouveaux partenaires 0,50 (barème n° 2). Le modèle pèse
  0 sous son seuil, puis de 0,5 à 1. Le score donne une priorité, pas une probabilité.
- **Nouvelle analyse :** un cas connu n'est pas répété ; s'il s'étend, l'alerte ouverte est
  complétée. Si elle était déjà traitée, une nouvelle alerte est créée. L'analyse est
  incrémentale : seules les détections qui touchent une transaction arrivée depuis la dernière
  analyse sont examinées (table `etat_analyse`).
- **Statuts :** `NOUVELLE`, puis `EN_COURS` (prise en charge, facultative), puis `CONFIRMEE` ou
  `REJETEE`, puis `CLOTUREE`. Une alerte clôturée garde sa décision (colonne `decision`).
- **Décision :** réservée à un analyste actif, définitive et inscrite dans l'historique, comme la
  prise en charge, la clôture et chaque observation ajoutée.

Une base créée avant cette étape doit être recréée : `ouvrir_base` le signale.

## Connexion, rôles et journal d'activité (scénario 8)

```powershell
python scenario8.py   # démonstration, dans une base temporaire
python utilisateurs.py creer-admin --nom "Prénom Nom" --email admin@exemple.ma
python app.py         # puis ouvrir http://127.0.0.1:5000
```

L'administrateur crée ensuite les comptes des analystes dans l'application.

| Rôle | Pages |
|---|---|
| Les deux | Tableau de bord, notifications, changement de son mot de passe |
| `ANALYSTE` | Transactions (recherche, détail, saisie, import CSV), comptes et alertes (liste, détail, décision) |
| `ADMIN` | Administration (modèles, poids des règles, imports), utilisateurs et journal |

- **Mots de passe :** hachés avec scrypt, 10 caractères minimum. Après 5 échecs en 15 minutes, le
  compte est bloqué jusqu'à l'expiration de ce délai ou à une réinitialisation par un administrateur.
- **Sessions :** fermées après 30 minutes d'inactivité. Désactiver un compte, changer son rôle ou
  son mot de passe agit immédiatement sur les sessions ouvertes.
- **Journal :** connexions, échecs, accès refusés, imports, saisies, décisions et
  gestion des comptes. La base refuse
  de modifier ou d'effacer une ligne.
- **Base existante :** le journal y est ajouté à la première ouverture, sans perte de données.

**Limites :** l'application n'écoute que sur l'ordinateur local ; une mise en ligne demanderait
HTTPS. Une personne qui a accès au fichier `fraude.db` peut contourner ces protections. Les
imports lancés en ligne de commande n'ont pas d'auteur et ne sont pas inscrits au journal.

## Sous-graphe et évolution d'un compte (scénarios 3 et 4)

```powershell
python scenarios_3_et_4.py   # démonstration, dans une base temporaire
```

- **Sous-graphe :** chaque alerte dessine ses comptes et ses flux, de gauche à droite, ou en
  cercle pour un circuit. Les autres opérations des mêmes comptes apparaissent en pointillé
  (10 flux au maximum).
- **Évolution d'un compte :** sur la période choisie (heures simulées), indicateurs d'activité,
  solde et montants des 60 dernières opérations. La ligne du solde est
  coupée quand des opérations manquent dans les données : c'est fréquent avec l'échantillon PaySim.
- **Scénario 3 (compte mule) :** plusieurs émetteurs convergent vers un compte, vidé ensuite.
- **Scénario 4 (montant inhabituel) :** un très gros virement après une suite de petits paiements.

## Assistant (scénario 6)

```powershell
Copy-Item .env.example .env      # puis mettre sa clé OpenRouter dans .env
python scenario6.py              # démonstration avec OpenRouter, dans une base temporaire
python scenario6.py --simule     # la même sans Internet, avec un modèle remplacé par un script
```

L'analyste pose ses questions dans la page Assistant. Le modèle appelle des fonctions qui lisent la
base (`assistant.py`), puis rédige sa réponse. Il n'a aucun moyen de modifier une donnée ni de
traiter une alerte.

- **Modèle :** `openrouter/free` par défaut, qui choisit un modèle gratuit et peut donc varier d'une
  question à l'autre. `OPENROUTER_MODEL` en fixe un autre, compatible avec les outils.
- **Données envoyées :** la question, les échanges précédents et les alertes, comptes et montants
  utiles. Ni les noms des utilisateurs, ni les commentaires des décisions. Les données de PaySim
  sont simulées ; de vraies données bancaires demanderaient un hébergement adapté.
- **Limites :** un modèle peut se tromper, même avec de bonnes données. Les discussions sont gardées
  en mémoire et perdues au redémarrage ; le journal note les outils utilisés, pas les questions.

## Notifications des clients (scénario 9)

```powershell
python scenario9.py                # démonstration : simulation, puis serveur d'envoi local
python notifications.py envoyer    # envoie ce qui reste, sans passer par l'application
```

Quand une alerte à risque élevé (score de 80 ou plus) est créée, un message est adressé au client
dont le compte paraît victime : `compte_vide`, `montant_inhabituel` et `modele`. Le titulaire d'un
compte mule, d'un circuit ou d'un fractionnement n'est pas prévenu, car il en est peut-être l'auteur.

- **Canal :** simulé par défaut, avec des adresses fictives en `.invalid`. Si les lignes `SMTP_` de
  `.env` sont remplies, de vrais emails partent, tous vers `SMTP_BOITE_DE_TEST`.
- **Contenu :** prudent, sans affirmer une fraude, ni montant, ni numéro de compte complet.
- **Suivi :** la page Notifications et celle de l'alerte donnent le message, le canal et l'état.
  « Envoyée » signifie acceptée par le canal, pas lue.
- **Échec :** relance automatique à l'analyse suivante, jusqu'à 3 tentatives, puis par
  l'administrateur. Un envoi interrompu peut être relancé après 10 minutes. Une panne ne bloque ni
  l'import ni l'analyse.

## Pages de l'application (scénarios 5 et 7)

```powershell
python scenarios_5_et_7.py   # démonstration, dans une base temporaire
```

- **Scénario 5 (circuit) :** import du CSV, recherche des circuits, dessin du trajet de l'argent,
  décision, puis mise à jour du tableau de bord.
- **Scénario 7 (saisie manuelle) :** l'analyste saisit une transaction ; elle est contrôlée,
  enregistrée puis analysée aussitôt par le modèle et les règles.
- **Import dans l'application :** 20 Mo maximum ; les lignes rejetées se téléchargent. Au-delà,
  utiliser `detecter.py`.
- **Modèles :** la page Administration les affiche. L'entraînement se lance avec
  `entrainer_modeles.py` ; le modèle produit devient actif à l'analyse suivante.

## Tests

```powershell
pip install -r requirements-dev.txt
python -m pytest -n 6 --dist loadscope             # tous les tests, sur 6 processus
python -m pytest -m fonctionnel                    # tests fonctionnels du §10.2 seulement
python -m pytest -n 6 --dist loadscope --tableau   # et réécrit le tableau de tests
```

Résultats : [tests/tableau_de_tests.md](tests/tableau_de_tests.md). Les tests n'utilisent ni
`fraude.db`, ni Internet, ni vraie messagerie. Les vraies réponses du chatbot se vérifient à part,
avec `python scenario6.py`.

## Écarts connus

Les écarts avec le cahier des charges et les limites sont dans le chapitre 3 du rapport complet et dans
les parties 7 et 8 de la synthèse.
