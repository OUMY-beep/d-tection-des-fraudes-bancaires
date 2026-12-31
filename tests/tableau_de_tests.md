# Tableau de tests

Écrit par `pytest --tableau` le 31/12/2026 à 18:39, à partir des résultats de cette exécution. Ne pas modifier à la main.

**119 tests réussis sur 119**, dont 15 tests fonctionnels.

## Tests fonctionnels (cahier des charges, §10.2)

Ils passent par les vraies pages de l'application, avec une base temporaire et le fichier `donnees/demo_paysim.csv`.

### 1. Importer et consulter un fichier de transactions valide ; détecter un fichier incorrect

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-01 | Importer le CSV de démonstration, puis ouvrir la liste et un détail | Toutes les lignes sont enregistrées et consultables | 5477 lignes sur 5477 ; liste et détail affichés | Conforme |
| TF-02 | Importer un fichier sans les colonnes obligatoires | Import refusé avec un message, rien n'est enregistré | Import refusé, 0 transaction enregistrée | Conforme |
| TF-03 | Importer un fichier avec une ligne valide et une ligne à montant négatif | La ligne valide est gardée, l'autre est écartée avec sa raison | 1 ligne gardée, 1 rejetée et listée dans le rapport téléchargé | Conforme |

### 2. Lancer la détection et consulter un score ou un indicateur de risque

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-04 | Importer le fichier de démonstration, puis ouvrir l'alerte prioritaire | Les alertes sont créées ; score, niveau de risque et facteurs sont affichés | 119 alertes de 8 types ; première : score 100, risque élevé | Conforme |
| TF-05 | Saisir un virement de tout le solde, puis un paiement ordinaire | Le virement est jugé suspect et crée une alerte, le paiement non | Virement : alerte de score 100 ; paiement : aucune alerte | Conforme |

### 3. Explorer les relations entre comptes sur un graphe transactionnel

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-06 | Ouvrir une alerte « compte mule », puis suivre un compte du graphe | Le graphe montre tous les comptes de l'alerte et mène à leurs opérations | 10 comptes de l'alerte dessinés ; 9 relations retrouvées dans la page du compte | Conforme |

### 4. Sélectionner une période et examiner les indicateurs temporels

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-07 | Ouvrir un compte, puis choisir une période | Opérations et indicateurs sont limités à la période | De 5 à 3 opérations ; 1,5 par 24 h, délai médian 3 h, 3 bénéficiaires, total sorti 90 | Conforme |
| TF-08 | Choisir une période sans opération, puis une période inversée | La page l'indique, sans erreur | Messages « Aucune opération » et « Période ignorée » affichés | Conforme |

### 5. Générer une alerte, modifier son statut et conserver son historique

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-09 | Créer une alerte, la prendre en charge, la commenter, la confirmer avec une note, tenter de la rejeter, puis la clôturer | Nouvelle, En cours, Confirmée puis Clôturée ; le rejet est refusé ; chaque action reste dans l'historique avec son auteur | Nouvelle, En cours, Confirmée puis Clôturée ; rejet refusé ; 5 événements dans l'historique, auteur compris | Conforme |

### 6. Vérifier le contrôle d'accès selon le profil utilisateur

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-10 | Ouvrir chaque page sans être connecté | Retour à l'écran de connexion | 12 pages sur 12 renvoient à la connexion | Conforme |
| TF-11 | Ouvrir les pages de l'autre rôle, en analyste puis en administrateur | Accès refusé (403) et inscrit au journal | 11 accès refusés, 11 inscrits au journal | Conforme |

### 7. Vérifier le déclenchement, le contenu et la traçabilité des notifications envoyées vers des coordonnées de test

| N° | Étapes | Résultat attendu | Résultat obtenu | État |
|---|---|---|---|---|
| TF-12 | Importer le fichier de démonstration, puis relancer l'analyse | Une notification par alerte à risque élevé dont le titulaire paraît victime, sans doublon | 58 notifications pour 58 alertes concernées ; aucune de plus après une nouvelle analyse | Conforme |
| TF-13 | Lire tous les messages créés | Message prudent, sans fraude affirmée ni numéro de compte complet, vers une adresse fictive | 58 messages conformes sur 58 | Conforme |
| TF-14 | Ouvrir la page Notifications et l'alerte concernée, en analyste | Alerte, canal, adresse, message et état d'envoi sont consultables | État « Envoyée », canal « simulation », adresse et message affichés | Conforme |
| TF-15 | Envoyer un email à la boîte de test, couper le serveur, puis relancer | Email reçu par la boîte de test seulement ; l'échec est tracé, puis corrigé | Email reçu ; échec « serveur injoignable » tracé ; envoyé à la 2e tentative | Conforme |

## Tous les tests pytest

| Fichier | Réussis | Échoués | Non exécutés |
|---|---|---|---|
| `test_assistant.py` | 12 | 0 | 0 |
| `test_bareme.py` | 10 | 0 | 0 |
| `test_connexion.py` | 15 | 0 | 0 |
| `test_demonstration.py` | 2 | 0 | 0 |
| `test_detecter.py` | 3 | 0 | 0 |
| `test_detecteurs.py` | 8 | 0 | 0 |
| `test_figures.py` | 9 | 0 | 0 |
| `test_fonctionnels.py` | 15 | 0 | 0 |
| `test_import.py` | 8 | 0 | 0 |
| `test_modele.py` | 4 | 0 | 0 |
| `test_moteur.py` | 11 | 0 | 0 |
| `test_notifications.py` | 12 | 0 | 0 |
| `test_pages.py` | 10 | 0 | 0 |
