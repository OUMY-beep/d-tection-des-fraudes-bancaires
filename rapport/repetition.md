# Répétition de la soutenance

Déroulé prévu pour 12 minutes, à deux voix (A et B), puis les questions. Les durées sont des
repères : chronométrer deux répétitions complètes et ajuster.

## Avant de commencer

1. `python demonstration.py` : toutes les étapes doivent afficher OK, assistant réel compris.
2. `python demonstration.py --preparer` : crée `demo.db`, vide, et affiche les identifiants.
   Pour recommencer une répétition, supprimer `demo.db` et relancer la commande.
3. `python app.py --base demo.db`, puis ouvrir http://127.0.0.1:5000.
4. Deux fenêtres : une en analyste, une en navigation privée en administrateur.
5. Garder prêts : `donnees/demo_paysim.csv`, le rapport en PDF, `tests/tableau_de_tests.md`.
6. Couper les notifications de l'ordinateur et vérifier Internet, le chargeur et le projecteur.

La session se ferme après 30 minutes d'inactivité : se connecter juste avant de passer.

## Déroulé

| Temps | Voix | À montrer | À dire |
|---|---|---|---|
| 0:00 | A | Page de titre du rapport | Une transaction peut paraître normale seule et suspecte avec les autres. L'application repère ces cas, les explique, et laisse l'analyste décider. |
| 1:00 | A | Diagramme d'architecture | Un modèle juge chaque transaction, sept règles regardent le temps et les relations. Le moteur combine les deux en un score. |
| 2:00 | B | Fenêtre administrateur : ouvrir `/alertes` | Chaque rôle a ses pages. Ici l'accès est refusé, et ce refus est inscrit au journal. |
| 2:45 | A | Analyste : Transactions, importer `demo_paysim.csv` | 5 477 lignes contrôlées, enregistrées et analysées en quelques secondes : 119 alertes. |
| 3:45 | A | Tableau de bord | Les alertes par type et par jour, et celles à traiter en premier. |
| 4:30 | B | Alertes, type « Compte mule », ouvrir l'alerte 21 | Huit comptes alimentent le même compte, vidé ensuite. Le score est une priorité, pas une probabilité. |
| 6:00 | B | Alerte 31, puis son compte, puis une période | De petits paiements, puis 444 755 d'un coup, contre 953 d'habitude. Les indicateurs suivent la période choisie. |
| 7:15 | A | Nouvelle transaction : virement de 5 000, solde 5 000, de C7001 vers C7002 | Analysée aussitôt : le compte est vidé, une alerte est créée. |
| 8:00 | A | Notifications, puis « Voir le message » dans l'alerte | Le client est prévenu par un canal simulé. Le message n'affirme jamais une fraude. |
| 8:45 | B | Alerte 21, « Demander à l'assistant » | Pendant l'attente (jusqu'à 30 secondes) : il lit la base avec des outils en lecture seule et ne peut rien décider. |
| 10:00 | B | Alerte 21 : confirmer avec une note, puis historique | La décision est humaine, signée, datée et définitive. |
| 10:45 | A | Tableau de tests | Tous les tests automatiques passent, dont 15 tests fonctionnels pour les 7 points du §10.2. |
| 11:15 | B | Limites du rapport | Le modèle apprend surtout « le compte est vidé » : c'est pourquoi les règles sont nécessaires. |

## En cas de problème

| Problème | Solution |
|---|---|
| Pas d'Internet, ou assistant trop lent | Dans un autre terminal : `python scenario6.py --simule`, en disant que le modèle est simulé |
| Import trop lent ou page bloquée | Continuer sur les captures du rapport |
| Port 5000 occupé | `python app.py --base demo.db --port 5001` |
| Mot de passe perdu ou compte bloqué | Supprimer `demo.db`, puis relancer l'étape 2 |

## Questions probables

**Pourquoi la régression logistique et pas XGBoost ?** À égalité parfaite sur la validation, nous
avions décidé de garder le plus simple. XGBoost fait un peu mieux sur le test (rappel de 99,7 %
contre 98,6 %), mais changer après avoir vu le test aurait faussé l'évaluation.

**100 % de précision, n'est-ce pas suspect ?** Si, et nous l'avons vérifié. Dans PaySim, presque
toutes les fraudes vident exactement le compte : une règle d'une ligne atteint déjà 97,2 % de
rappel. Sans le solde de l'émetteur, XGBoost tombe à 16,8 %. Ce résultat ne vaut pas pour une vraie
banque.

**Y a-t-il une fuite d'information ?** Le découpage suit le temps et les variables sont connues
avant l'opération. Les soldes d'après et l'heure sont exclus.

**Les règles trouvent les 50 cas : est-ce une preuve ?** Non. Nous avons créé ces cas et choisi les
seuils en les connaissant. Cela prouve que les règles fonctionnent, pas leur efficacité réelle.

**Pourquoi pas de réseau de neurones sur graphes ?** Dans PaySim, seuls 1 769 comptes sur
plus de 9 millions émettent et reçoivent à la fois : il y a très peu de chaînes à apprendre. Des règles sont aussi plus faciles à
expliquer à l'analyste. C'est une suite possible, avec des données plus riches.

**Comment le score est-il calculé ?** `100 x (1 - (1 - règle) x (1 - modèle))` : deux signaux
d'accord donnent un score plus haut qu'un seul. Les poids des règles sont un choix métier.

**L'assistant peut-il inventer ?** Un modèle de langage le peut. Nous limitons ce risque : consignes
strictes, données lues par des outils, liens vers les alertes citées, aucun droit d'écriture.
Pendant les essais, il a ajouté une devise absente des données ; la consigne a été corrigée.

**Des données bancaires partent-elles chez un tiers ?** Oui, les données utiles à la réponse vont à
OpenRouter. C'est acceptable ici car PaySim est simulé ; pour une vraie banque, il faudrait un
modèle hébergé en interne.

**Pourquoi ne pas prévenir le titulaire d'un compte mule ?** Il est peut-être l'auteur : le prévenir
l'alerterait de l'enquête.

**Que manque-t-il ?** Voir la partie 7 du rapport : quelques indicateurs du tableau de bord, le tri,
et les questions à l'assistant sur une période.
