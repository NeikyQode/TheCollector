# Grille de notation : note de CONCEPTION (0-100)

Cette note juge **la conception visible** d'un jeu (ce que montrent l'icône, les miniatures, le titre,
la description, les game passes et les badges), **pas son succès**. Les fiches ne contiennent volontairement
ni joueurs, ni visites, ni likes : ne va pas les chercher, et ne note pas un jeu plus haut parce que tu le connais.

**Note globale** = moyenne pondérée : DA 25 % · concept 20 % · accroche 15 % · rétention 20 % · monétisation 10 % · finition 10 %.

**Utilise toute l'échelle.** Un jeu « correct sans plus » vaut 40-55. 80+ est réservé à ce qui égale les
meilleurs jeux de la plateforme. Moins de 20 = absent / cassé / placeholder. Sois cohérent d'un lot à l'autre :
relis 2-3 notes précédentes avant de commencer un lot.

## 1. Direction artistique (art_direction, 25 %)
Cohérence et identité visuelle : palette, éclairage, style assumé, lisibilité, qualité des modèles et des UI.
- **20** : assets gratuits mélangés, aucune palette, éclairage par défaut, captures vides ou floues.
- **50** : style identifiable mais générique (le « simulator » standard), quelques incohérences, UI correcte.
- **80** : identité forte et reconnaissable, palette maîtrisée, éclairage travaillé, UI sur mesure et cohérente.

## 2. Clarté du concept (concept_clarity, 20 %)
Comprend-on en 3 secondes ce qu'on fait dans ce jeu et pourquoi c'est amusant ?
- **20** : impossible de deviner le gameplay ; titre et images sans rapport.
- **50** : genre compréhensible, mais promesse floue ou identique à 1 000 autres jeux.
- **80** : fantasme clair et original (« deviens X », « survis à Y »), lisible dès l'icône et la 1re miniature.

## 3. Accroche (hook, 15 %)
Icône + titre + 1re miniature donnent-ils envie de cliquer ? (contraste, personnage/émotion, lisibilité en petit,
titre court et cherchable, promesse ou nouveauté visible : UPDATE, événement…)
- **20** : icône illisible ou par défaut, titre générique ou bourré de mots-clés.
- **50** : propre mais banale ; ne se démarque pas dans une grille de jeux.
- **80** : icône qui saute aux yeux en 150 px, émotion/action, titre mémorable, accroche nette.

## 4. Design de rétention (retention_design, 20 %)
Quelles raisons de revenir sont visibles ? Compte les boucles (liste ci-dessous) **et** leur cohérence.
Indices : badges de progression (entonnoir), passes « 2x », mentions dans la description (codes, MAJ hebdo,
événements), UI de quêtes/récompenses sur les captures.
- **20** : aucune boucle visible, jeu « une partie et c'est fini ».
- **50** : 1-2 boucles classiques (progression + collection) sans profondeur visible.
- **80** : plusieurs boucles imbriquées (progression + collection + événements + social), calendrier de contenu visible.

## 5. Design de monétisation (monetization_design, 10 %)
Les passes sont-ils pensés (et non juste « nombreux ») ? Gamme de prix (petit achat d'impulsion → offre premium),
bénéfices clairs, cohérents avec la boucle, sans « pay-to-win » qui casse le jeu.
- **20** : aucun pass, ou passes incompréhensibles / prix aberrants.
- **50** : quelques passes standards (VIP, 2x) sans échelle de prix réfléchie.
- **80** : gamme complète et lisible (≈ 25-100 / 200-500 / 1 000+ R$), bénéfices liés à la boucle principale.

## 6. Finition (polish, 10 %)
Soin général : captures propres, UI sans fautes, description structurée (mises à jour, règles, codes),
miniatures nombreuses et variées, nom et icône à jour.
- **20** : description vide ou copiée, une seule capture, éléments par défaut.
- **50** : correct mais inégal.
- **80** : tout est soigné, cohérent et à jour.

## Boucles de rétention à repérer (retention_hooks)
Écris les clés séparées par des virgules :
- `progression` : Progression (niveaux, zones, stats)
- `collection` : Collection (pets, unités, objets à compléter)
- `rebirth` : Rebirth / prestige
- `daily_quests` : Quêtes quotidiennes / missions
- `login_rewards` : Récompenses de connexion
- `limited_events` : Événements limités / saisons
- `leaderboards` : Classements
- `social_coop` : Social / coop
- `trading` : Échanges entre joueurs
- `gacha_rng` : Gacha / RNG (œufs, tirages, raretés)
- `building` : Construction / personnalisation

## Champs descriptifs
- `visual_style` : un de `low-poly`, `cartoon`, `anime`, `réaliste`, `stylisé`, `pixel / voxel`, `classique Roblox`, `horreur sombre`, `autre`
- `target_audience` : un de `enfants (<9)`, `jeunes (9-12)`, `ados (13-17)`, `tous publics`, `17+`
- `target_age` : fourchette estimée (ex. `9-13`)
- `core_loop` : la boucle principale en une phrase (ex. « tuer des mobs → loot → monter de niveau → nouvelle zone »)
- `strengths` / `weaknesses` : 1-2 phrases chacun, concrets (ce qu'un créateur devrait copier / éviter)
- `notes` : facultatif

## Format de notes.json
Une liste d'objets (un par jeu) :

```json
[
  {"universe_id": 123, "art_direction": 62, "concept_clarity": 70, "hook": 55, "retention_design": 48,
   "monetization_design": 40, "polish": 50, "target_age": "9-13", "target_audience": "jeunes (9-12)",
   "visual_style": "cartoon", "core_loop": "…", "retention_hooks": "progression,collection,rebirth",
   "strengths": "…", "weaknesses": "…", "notes": ""}
]
```
`design_score` est calculé automatiquement à l'import.
