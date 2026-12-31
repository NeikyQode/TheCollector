# TheCollector : données légères

`thecollector_leger.zip` (88,5 Mo) contient `thecollector_leger.db`, une base SQLite de 226 Mo.

- **Période** : relevés du 08/11/2026 au 30/12/2026 (le 30/12 s'arrête à 08 h 09 UTC).
- **Source** : données publiques de Roblox uniquement (API en lecture seule, sans compte).
- **Tables** : `games` (135 344 jeux), `daily` (1 800 714 lignes : un relevé par jeu et par jour, maximum de joueurs connectés, visites, favoris, likes, dislikes), `metrics` (indicateurs calculés), `random_sample` (15 992 jeux trouvés au hasard), `passes` (420 931), `badges` (479 612).
- **Limites** : la base trouve surtout les jeux visibles, donc les taux de réussite sont gonflés ; `random_sample` donne une idée des vraies chances. Les relevés sont espacés : un pic mesuré est un minimum.

Le programme est sur la branche `main`.
