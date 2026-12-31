# TheCollector sur un serveur : version légère, sans root

Le serveur relève les jeux même quand ton PC est éteint. Ton PC récupère les nouveautés quand il s'allume et garde tout l'historique.

## Ce que fait le serveur (et rien d'autre)
- **Aucun root, aucun sudo, aucun service permanent, aucun port ouvert, aucun tableau de bord.** Tout est dans `~/thecollector` d'un compte simple, lancé par `cron`.
- **Débit fixe et bas** : au plus 1 requête toutes les 3 s, jamais en parallèle, une seule tâche à la fois. Environ 5 000 requêtes par jour en moyenne (0,06 par seconde). En cas de refus « 429 », il ralentit encore (le 1er relevé à 1,5 s en a reçu 8 sur 94 : pause doublée depuis).
- Les tâches :
  | Quand | Quoi | Durée |
  |---|---|---|
  | Toutes les heures | relevé des ~3 000 jeux qui comptent (les plus joués, les récents qui ont des joueurs, la liste de suivi) | ~3 min |
  | Chaque nuit, 3 h 20 | nouveaux jeux (classements + recherche), puis relevé des jeux qui ont au moins 1 joueur (~26 000) | ~40 min |
  | Le dimanche, 3 h 20 | même chose, mais relevé de tous les jeux (les jeux morts une fois par semaine seulement, pour voir s'ils renaissent) | ~2 h |
  | Le mercredi, 13 h 30 | passes et badges de 600 jeux | ~1 h 15 |
  | Chaque nuit, 5 h 40 | ménage : efface les relevés de +8 jours déjà reçus par le PC | quelques secondes |
- **Disque stable (~300 Mo)** : le serveur garde la liste des jeux et 8 jours de relevés. Chaque nuit, il efface les relevés de plus de 8 jours **que le PC a confirmé avoir reçus**. Si le PC reste éteint longtemps, rien n'est perdu.
- **Pas de mise à jour automatique** : le code ne change que quand tu lances `5_mettre_a_jour_code.bat`.
- Ce qu'il contacte : uniquement les API publiques de Roblox (lecture seule, sans compte).

## Pour l'admin du serveur (une seule fois, 1 min)
Remplace `utilisateur` par le nom de compte de ton choix.
```
sudo adduser --disabled-password --gecos "" utilisateur
sudo -u utilisateur mkdir -p -m 700 /home/utilisateur/.ssh
echo "COLLER_ICI_LA_CLE_PUBLIQUE" | sudo -u utilisateur tee /home/utilisateur/.ssh/authorized_keys
sudo chmod 600 /home/utilisateur/.ssh/authorized_keys
```
Il faut `python3` (3.10 ou plus) et que cron soit autorisé pour ce compte. Pour tout arrêter : `sudo crontab -u utilisateur -r`. Pour tout supprimer : `sudo deluser --remove-home utilisateur`.

## Pour toi (sur le PC)
1. `1_creer_cle.bat` : crée ta clé et la copie (Ctrl+V). Envoie-la à l'admin du serveur. C'est la partie publique, sans risque.
2. Quand l'admin a créé le compte : mets `THECOLLECTOR_SERVEUR=utilisateur@ADRESSE` dans `.env` (ou tape l'adresse quand `2_installer_serveur.bat` la demande). Il envoie le code + ta base actuelle et fait un 1er relevé de test.
3. Ferme `lancer_collecte.bat` sur le PC et ne l'utilise plus.
4. `6_activer_au_demarrage.bat` : à chaque démarrage de Windows, le PC récupère les nouveautés tout seul (`7_desactiver_au_demarrage.bat` pour arrêter).

Ensuite :
- `3_recuperer_base.bat` : récupère les nouveautés à la main (quelques Mo).
- `lancer_app.bat` : le tableau de bord, comme avant, sur le PC.
- `4_etat_serveur.bat` : tâches installées, relevés des 24 dernières heures, place prise, dernières tâches.
- `5_mettre_a_jour_code.bat` : après une modification du code.

## Ce qui reste sur le PC
Captures en jeu (il faut Roblox et Windows), vidéos YouTube, doc officielle Roblox et wikis (lancés tout seuls après la récupération au démarrage), topos et analyses.
