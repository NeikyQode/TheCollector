# TheCollector

Collecte massive et analyse des jeux Roblox, pour comprendre ce qui fait marcher un jeu et estimer tes chances selon un objectif précis.

- **Collecte massive** : classements Découvrir, recherche Roblox sur des centaines de mots-clés, tous les jeux des créateurs trouvés (effet boule de neige), et un **échantillon aléatoire** de jeux (y compris ceux à 0 joueur).
- **Beaucoup de métadonnées** : joueurs connectés, visites, favoris, likes / dislikes, genre et sous-genre, créateur, joueurs max par serveur, dates de création et de mise à jour, icône, description, **game passes et leurs prix**, **badges et nombre d'obtentions**, images et vidéos, ancienneté du créateur, membres du groupe.
- **Historique horodaté** dans SQLite pour suivre les tendances.
- **Indicateurs** de qualité, de rétention et de monétisation.
- **Une appli** dans ton navigateur : vue d'ensemble, liste filtrable, fiche par jeu, genres et probabilités.

Python 3.10+ uniquement, rien à installer, aucune clé API.

## Installation

1. Installe Python 3.10 ou plus (sur Windows, coche « Add Python to PATH »).
2. Télécharge ce dépôt (bouton **Code** > **Download ZIP**, ou `git clone`), puis ouvre le dossier.
3. Optionnel : copie `.env.example` en `.env` pour régler l'emplacement de la base. Sans `.env`, tout marche avec les réglages par défaut.
4. Vérifie que tout va bien, sans réseau : `python -m unittest discover tests`

Aucune dépendance n'est requise pour la collecte et le tableau de bord. Seule la bibliothèque de vidéos installe `yt-dlp` et `youtube-transcript-api` (fait par `lancer_videos.bat`).

## Commandes principales

| Commande | Ce qu'elle fait |
|---|---|
| `python -m roblox_tracker crawl` | Collecte massive en continu (ou `lancer_collecte.bat`) |
| `python -m roblox_tracker app` | Tableau de bord sur http://127.0.0.1:8765 (ou `lancer_app.bat`) |
| `python -m roblox_tracker collect` | Une collecte tout de suite |
| `python -m roblox_tracker top` | Classement de la dernière collecte |
| `python -m roblox_tracker trends` | Jeux qui montent |
| `python -m roblox_tracker genres` | Offre et demande par genre |
| `python -m roblox_tracker predict` | Probabilités selon un objectif (ou `lancer_prediction.bat`) |
| `python -m roblox_tracker --help` | Toutes les commandes |

## Le serveur est optionnel

Tout fonctionne sur un seul PC. Le dossier `serveur/` sert seulement si tu veux qu'une machine Linux continue les relevés quand ton PC est éteint (voir `serveur/LISEZMOI.md`). L'adresse du serveur se met dans `.env` (`THECOLLECTOR_SERVEUR=compte@adresse`), qui n'est jamais envoyé sur GitHub.

## Les données (branche `donnees`)

Le code ne contient aucune donnée. Une base légère est sur la branche **`donnees`** de ce dépôt : `thecollector_leger.zip` (88,5 Mo compressé, 226 Mo une fois décompressé), à ouvrir avec SQLite.

| Table | Lignes | Contenu |
|---|---|---|
| `games` | 135 344 | Les jeux : nom, description, créateur, genre, joueurs max, dates de création et de mise à jour |
| `daily` | 1 800 714 | Un relevé par jeu et par jour : maximum de joueurs connectés, visites, favoris, likes, dislikes |
| `metrics` | 135 344 | Indicateurs calculés (pic, moyenne, rétention, monétisation, notes) |
| `random_sample` | 15 992 | Les jeux trouvés au hasard (pour des taux non biaisés) |
| `passes` | 420 931 | Game passes et prix |
| `badges` | 479 612 | Badges et nombre d'obtentions |

- **Période** : relevés du 08/11/2026 au 30/12/2026 (le 30/12 s'arrête à 08 h 09 UTC). Rien avant le 08/11 : le vrai pic des jeux plus anciens est inconnu.
- **Source** : uniquement des données publiques de Roblox (API en lecture seule, sans compte).
- **Limites** : la base trouve surtout les jeux visibles, donc les taux de réussite sont gonflés ; seule la table `random_sample` donne une idée des vraies chances. Les relevés sont espacés : un pic mesuré est un minimum.


## Utilisation (Windows)

1. **Double-clic sur `lancer_collecte.bat`** et laisse la fenêtre ouverte (des heures, voire des jours). La base grossit à chaque cycle de 30 min, et tout est enregistré au fur et à mesure : tu peux fermer quand tu veux et relancer plus tard, la collecte reprend où elle s'était arrêtée.
2. **Double-clic sur `lancer_app.bat`** : le tableau de bord s'ouvre dans ton navigateur (http://127.0.0.1:8765). Tu peux l'ouvrir pendant que la collecte tourne.

### Ce que fait un cycle de collecte

| Étape | Ce qu'elle apporte |
|---|---|
| Découvrir | Les jeux mis en avant par Roblox et leur position dans chaque classement |
| Recherche | Les jeux trouvés pour chaque mot-clé de `keywords.txt`, plus les mots fréquents des noms de jeux trouvés (ajoutés automatiquement) |
| Créateurs | Tous les jeux publics de chaque créateur et groupe découvert |
| Échantillon aléatoire | Des blocs d'IDs de jeux pris au hasard : des jeux représentatifs, pas seulement ceux qui marchent |
| Infos créateurs | Ancienneté des comptes, membres des groupes |
| Enrichissement | Game passes, badges, médias, liens sociaux (jusqu'à 3 000 jeux par cycle) |
| Indicateurs | Recalcul des scores |

Depuis la v2.1, **toutes ces étapes tournent en parallèle** pendant tout le cycle : Roblox limite chaque endpoint séparément (jeux des groupes 30 req/min, badges 100/min, infos groupes 6/min...), donc une étape lente ne bloque plus les autres. Les connexions HTTPS sont réutilisées et les réponses compressées. Les IDs aléatoires ont leur propre file de débit : leurs refus 429 ne ralentissent plus le reste. En fin de cycle, la console affiche le débit (jeux/min, requêtes/s) et le nombre de refus 429.

Toutes les 3 h, un relevé complet met à jour joueurs, visites et favoris de tous les jeux connus, ce qui construit l'historique. Il tourne en arrière-plan, sans arrêter la découverte.

## Le tableau de bord

- **Vue d'ensemble** : taille de la base, répartition des jeux par nombre de joueurs, joueurs par genre, jeux qui montent.
- **Jeux** : tableau filtrable (genre, joueurs, visites, âge, qualité, échantillon) et triable par n'importe quelle colonne. Un clic ouvre la fiche : historique, passes avec prix, entonnoir des badges, description, lien vers le jeu.
- **Genres** : offre (nb de jeux) face à la demande (joueurs), part des jeux qui dépassent 100 et 1 000 joueurs, la même part parmi les jeux récents, et le graphique demande / concurrence.
- **Probabilités** : choisis un objectif (ex. 1 000 joueurs connectés). Tu obtiens la probabilité de base de l'atteindre, comment elle varie selon chaque caractéristique, et le classement des facteurs qui augmentent ou diminuent le plus les chances. Les dimensions « Note de conception », « Style visuel », « Public visé » et « Boucle : … » (une par boucle de rétention) utilisent les jeux notés.
- **Plan de jeu** : choisis un genre et un objectif. L'appli compare les jeux qui l'atteignent (gagnants) à ceux qui échouent (perdants) dans ce genre et en tire une recette :
  - réglages médians (joueurs max, passes, prix, badges, MAJ, médias, description, âge) ;
  - fourchettes de prix et noms de passes les plus fréquents ;
  - entonnoir de badges ;
  - mots des titres ;
  - styles visuels et boucles de rétention dominants ;
  - les 10 jeux modèles à étudier (meilleur succès rapporté à l'ancienneté).

  Un avertissement s'affiche quand moins de 20 jeux sont comparés.
- **Collecte** : avancement (mots-clés, créateurs, échantillon), dernières collectes, erreurs.

## Note de conception (0-100)

Les chiffres ne disent pas si un jeu est *bien conçu*. TheCollector ajoute donc une **note de conception** donnée en regardant le jeu (icône, miniatures, titre, description, passes, badges) :

| Critère | Poids |
|---|---|
| Direction artistique | 25 % |
| Clarté du concept | 20 % |
| Accroche (icône, titre, promesse) | 15 % |
| Design de rétention (boucles visibles) | 20 % |
| Design de monétisation | 10 % |
| Finition | 10 % |

Chaque jeu noté reçoit aussi un style visuel, un public visé, sa boucle principale, ses boucles de rétention (progression, collection, rebirth, quêtes, connexion, événements, classements, coop, échanges, gacha, construction), ses forces et ses faiblesses. Le barème détaillé (ancrages 20 / 50 / 80) est dans `reviews/GRILLE.md`.

### Faire noter un lot

1. `python -m roblox_tracker review-export -n 50` choisit 50 jeux non notés, de tous genres :
   - 40 % au hasard parmi ceux qui ont au moins 1 000 visites ;
   - 30 % qui marchent ;
   - 30 % de moins de 6 mois.

   Il crée `reviews/lot_XXX/` avec, pour chaque jeu, l'icône, jusqu'à 4 miniatures, une planche contact (`planche.jpg`) et une `fiche.json`. La fiche ne contient **aucune métrique de succès** (ni joueurs, ni visites, ni likes) pour ne pas biaiser la note. Autres stratégies : `--strategy random | success | recent`.
2. Fais noter le lot : ouvre Claude Code dans le dossier TheCollector et demande « note le lot reviews/lot_XXX selon reviews/GRILLE.md ». Tu peux aussi remplir `notes_modele.json` toi-même et l'enregistrer sous `notes.json`.
3. `python -m roblox_tracker review-import reviews/lot_XXX/notes.json` importe les notes (la note globale est recalculée à l'import) et met à jour les indicateurs.

La note apparaît ensuite dans la liste **Jeux** (colonne triable, filtre « Notés seulement »), la fiche de chaque jeu (bloc **Conception**), **Genres** (note moyenne), **Probabilités** et **Plan de jeu**. Il faut plusieurs centaines de jeux notés pour que les comparaisons par genre soient solides.

## Les indicateurs (et leurs limites)

Roblox ne publie ni la rétention (D1 / D7) ni le temps de jeu. Ces informations ne sont visibles que par le créateur du jeu. TheCollector utilise donc des **approximations** :

| Indicateur | Calcul | Ce qu'il suggère |
|---|---|---|
| Likes (Wilson) | % de likes, corrigé quand il y a peu de votes | Satisfaction des joueurs |
| Favoris / 1 000 visites | favoris ÷ visites | Envie de revenir |
| Joueurs / 1 M visites | joueurs connectés ÷ visites | Jeu encore vivant, sessions longues |
| Nouveaux joueurs / jour | obtentions sur 24 h du badge le plus obtenu (souvent « Bienvenue ») | Acquisition |
| Part de retours estimée | 1 − nouveaux joueurs ÷ visites par jour | Rétention (approx.) |
| Entonnoir des badges | % de joueurs qui obtiennent chaque badge | Progression, profondeur du jeu |
| Mises à jour | date de dernière MAJ et nombre de MAJ vues | Jeu suivi par son créateur |
| Passes | nombre, prix médian et maximum | Stratégie de monétisation |

**Scores (0-100)** : rang centile parmi les jeux de ta base qui ont au moins 1 000 visites.
- *Qualité* = likes (comptés double), favoris par visite, fraîcheur de la MAJ, nb d'images, description, fréquence des MAJ.
- *Rétention* = part de retours, entonnoir des badges, favoris par visite, joueurs par visite.
- *Monétisation* = nombre de passes et prix médian.

Ce sont des heuristiques : utiles pour comparer, pas une vérité absolue. On ne peut pas juger automatiquement si un jeu est « beau ». Les icônes et miniatures sont dans la fiche pour que tu en juges toi-même.

**Pour des probabilités honnêtes**, filtre sur l'**échantillon aléatoire**. Les recherches et les classements surreprésentent les jeux qui marchent : sans ce filtre, les chances paraîtraient bien meilleures qu'en réalité.

## Commandes (pour aller plus loin)

```
python -m roblox_tracker crawl                     # collecte massive (= lancer_collecte.bat)
python -m roblox_tracker crawl --hours 6 --cycle 20
python -m roblox_tracker app                       # tableau de bord (= lancer_app.bat)
python -m roblox_tracker collect                   # collecte rapide (classements Découvrir seulement)
python -m roblox_tracker snapshot                  # relevé de tous les jeux connus
python -m roblox_tracker enrich -n 500             # enrichir 500 jeux
python -m roblox_tracker metrics                   # recalculer les indicateurs
python -m roblox_tracker top | trends | genres     # résumés dans le terminal
python -m roblox_tracker export --out exports      # tout exporter en CSV (Excel)
python -m roblox_tracker review-export -n 50       # préparer un lot de jeux à noter (conception)
python -m roblox_tracker review-import reviews/lot_001/notes.json   # importer les notes
```

Options utiles de `crawl` : `--search-pages` (pages par mot-clé, 10 par défaut), `--random-batches` (lots aléatoires par cycle, 300 ; seuls ~3 % des IDs sont de vrais jeux visités, les places vides ne sont pas gardées), `--random-mode uniform` (IDs tirés au hasard sur toute la plage plutôt que par blocs), `--enrich` (jeux enrichis par cycle, 3 000), `--snapshot-every` (heures entre deux relevés complets, 3).

Fichiers à personnaliser : `keywords.txt` (mots-clés de recherche), `watchlist.txt` (jeux à toujours suivre).

## Limites réalistes

- Roblox limite le débit (environ 300 requêtes par minute sur games.roblox.com). L'app respecte ces limites et ralentit d'elle-même si besoin. Une requête de détails couvre 50 jeux, mais l'enrichissement coûte 4 requêtes par jeu : compte quelques milliers de jeux enrichis par heure.
- Il existe des dizaines de millions de jeux, majoritairement vides : « tous les jeux » n'est pas atteignable, mais quelques jours de collecte donnent une base de plusieurs centaines de milliers de jeux, et l'échantillon aléatoire représente le reste.
- Non disponible publiquement : rétention réelle, temps de session, revenus en Robux, ventes de passes, produits développeur (dev products).

## Structure

```
TheCollector/
├── lancer_collecte.bat / lancer_app.bat
├── keywords.txt / watchlist.txt / .env.example
├── roblox_tracker/
│   ├── api.py         # appels Roblox, limiteur de débit par endpoint (calé sur x-ratelimit-limit)
│   ├── collector.py   # relevés (détails, votes, icônes)
│   ├── discovery.py   # recherche, créateurs, échantillon aléatoire
│   ├── enrich.py      # passes, badges, médias, liens
│   ├── metrics.py     # indicateurs et scores
│   ├── review.py      # note de conception : grille, export des lots, import des notes
│   ├── crawl.py       # boucle de collecte massive
│   ├── analysis.py    # top / tendances / export CSV
│   └── dashboard/     # serveur local + page web
├── reviews/           # GRILLE.md + lots de jeux à noter (images, fiches, notes.json)
├── tests/test_offline.py   # python -m unittest discover tests
└── data/roblox.db     # la base (créée automatiquement)
```

## Bibliothèque de vidéos de devs Roblox (14/11/2026)

`lancer_videos.bat` (ou automatiquement au début de `lancer_collecte.bat`, et chaque jour par le planificateur Windows) :
1. trouve les vidéos des chaînes de `videos_chaines.txt` et des recherches de `videos_recherches.txt` (yt-dlp) ;
2. lit leurs transcriptions publiques YouTube (youtube-transcript-api), 25 max par lancement (YouTube bloque au-delà d'environ 17 à la suite), pauses de 10-20 s, tous les jours ;
3. range les passages de ~45 s par sujet (boss, renaissance, prix des passes, rétention, pub, algorithme…) ;
4. croise avec `data/roblox.db` (jeux cités dans les vidéos + chiffres de la base par sujet) ;
5. écrit `exports/bibliotheque_videos.html` (fiches avec lien vers le bon moment de la vidéo) et `.json`.

Base séparée : `data/videos.db`. Journal du lancement automatique : `data/videos_log.txt`.
Refaire seulement les fiches sans rien télécharger : `python -m roblox_tracker videos --sans-collecte`.
