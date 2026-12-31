"""Ligne de commande : python -m roblox_tracker <commande>"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

from . import analysis, db
from .api import RobloxClient
from .collector import collect, now_iso, snapshot_all

ROOT = Path(__file__).resolve().parent.parent

# Les noms de jeux contiennent des emojis : sans ça, la console Windows (cp1252) plante à l'affichage
# (c'est ce qui arrêtait la lecture des wikis après le 1er jeu).
for _flux in (sys.stdout, sys.stderr):
    try:
        _flux.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def load_dotenv(path: Path) -> None:
    """Charge un .env simple (CLE=valeur) sans dépendance externe."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def read_ids(path: str | None) -> list[int]:
    if not path:
        return []
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line.isdigit():
            out.append(int(line))
    return out


def fmt(n) -> str:
    if n is None:
        return "-"
    if isinstance(n, float):
        return f"{n:.2f}"
    if isinstance(n, int):
        return f"{n:,}".replace(",", " ")
    return str(n)


def print_table(rows, cols: list[str]) -> None:
    if not rows:
        print("(aucune donnée : lance d'abord `collect`, deux fois minimum pour `trends`)")
        return
    data = [[fmt(r[c]) if c != "name" else str(r[c] or "")[:40] for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in data)) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  ".join("-" * w for w in widths))
    for row in data:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)))


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    raw = sys.argv[1:] if argv is None else argv
    if raw and raw[0] == "captures":  # captures EN JEU (vraie DA) via le client Roblox (Windows)
        from . import captures
        return captures.main(raw[1:])
    if raw and raw[0] == "savoir":  # documentation officielle Roblox (game design, UI, DA), relue tous les 7 jours
        from . import savoir
        return savoir.main(raw[1:])
    if raw and raw[0] == "topo":  # objectif -> dossier complet du thème (HTML + version pour Claude)
        from . import topo
        return topo.main(raw[1:])
    if raw and raw[0] == "wikis":  # wikis de joueurs : texte, tableaux et images d'interface (Windows)
        from . import wikis
        return wikis.main(raw[1:])
    if raw and raw[0] == "leger":  # mode léger pour un petit serveur (cron)
        from . import leger
        return leger.main(raw[1:])
    if raw and raw[0] == "relais":  # serveur -> PC : seulement le nouveau
        from . import relais
        return relais.main(raw[1:])
    if raw and raw[0] == "mecaniques":  # bibliothèque de mécaniques (recalcul à la demande)
        from . import mecaniques
        from .db import connect
        conn = connect(os.environ.get("ROBLOX_TRACKER_DB", str(ROOT / "data" / "roblox.db")))
        mecaniques.afficher(mecaniques.mettre_a_jour(conn))
        return 0
    if raw and raw[0] == "videos":  # bibliothèque de vidéos de devs Roblox (module séparé)
        from . import videos
        return videos.main(raw[1:])
    p = argparse.ArgumentParser(prog="roblox_tracker", description="Collecte et analyse des jeux Roblox")
    p.add_argument("--db", default=os.environ.get("ROBLOX_TRACKER_DB", str(ROOT / "data" / "roblox.db")))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="Faire une collecte maintenant")
    c.add_argument("--deep", action="store_true", help="Paginer chaque classement (plus de jeux, plus lent)")
    c.add_argument("--universe-ids", nargs="*", type=int, default=[], help="Jeux à suivre en plus (universeId)")
    c.add_argument("--place-ids", nargs="*", type=int, default=[], help="Jeux à suivre en plus (placeId de l'URL)")
    c.add_argument("--watchlist", default=str(ROOT / "watchlist.txt"), help="Fichier d'IDs à suivre (1 par ligne)")
    c.add_argument("--no-tracked", action="store_true", help="Ne pas re-collecter les jeux déjà en base")

    w = sub.add_parser("watch", help="Collecter en boucle")
    w.add_argument("--every", type=float, default=30, help="Minutes entre deux collectes (défaut 30)")
    w.add_argument("--deep", action="store_true")

    t = sub.add_parser("top", help="Classement de la dernière collecte")
    t.add_argument("--by", default="playing", choices=["playing", "visits", "favorites", "like_ratio", "up_votes"])
    t.add_argument("-n", type=int, default=20)

    tr = sub.add_parser("trends", help="Jeux qui montent sur une fenêtre de temps")
    tr.add_argument("--hours", type=float, default=24)
    tr.add_argument("--by", default="visits_per_hour",
                    choices=["visits_per_hour", "favorites_per_hour", "playing_delta", "playing_growth_pct"])
    tr.add_argument("-n", type=int, default=20)

    sub.add_parser("genres", help="Offre vs demande par genre")

    cr = sub.add_parser("crawl", help="Collecte massive en continu (recherche, créateurs, aléatoire, enrichissement)")
    cr.add_argument("--hours", type=float, default=None, help="Durée totale (défaut : jusqu'à Ctrl+C)")
    cr.add_argument("--cycle", type=float, default=30, help="Durée d'un cycle en minutes (défaut 30)")
    cr.add_argument("--snapshot-every", type=float, default=3, help="Relevé de tous les jeux toutes les N heures (défaut 3)")
    cr.add_argument("--keywords", default=str(ROOT / "keywords.txt"))
    cr.add_argument("--search-pages", type=int, default=10, help="Pages de résultats max par mot-clé")
    cr.add_argument("--random-batches", type=int, default=300, help="Lots de 50 IDs aléatoires par cycle (~1 %% des IDs sont de vrais jeux visités)")
    cr.add_argument("--random-mode", choices=["neighbors", "uniform"], default="neighbors")
    cr.add_argument("--enrich", type=int, default=3000, help="Jeux enrichis max par cycle")

    sn = sub.add_parser("snapshot", help="Nouveau relevé de tous les jeux connus")
    sn.add_argument("--min-playing", type=int, default=None)

    en = sub.add_parser("enrich", help="Enrichir des jeux (passes, badges, médias, liens)")
    en.add_argument("-n", type=int, default=200)

    sub.add_parser("metrics", help="Recalculer les indicateurs (qualité, rétention, monétisation)")

    ap = sub.add_parser("app", help="Ouvrir le tableau de bord dans le navigateur")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")

    e = sub.add_parser("export", help="Exporter la base en CSV")
    e.add_argument("--out", default=str(ROOT / "exports"))

    rx = sub.add_parser("review-export", help="Préparer un lot de jeux à noter (images + fiches sans métriques)")
    rx.add_argument("-n", type=int, default=50)
    rx.add_argument("--strategy", choices=["mixed", "random", "success", "recent"], default="mixed",
                    help="mixed = 40 %% au hasard (≥1 000 visites), 30 %% qui marchent, 30 %% récents (< 6 mois)")
    rx.add_argument("--seed", type=int, default=None)
    rx.add_argument("--out", default=str(ROOT / "reviews"))

    ri = sub.add_parser("review-import", help="Importer les notes de conception d'un lot (notes.json)")
    ri.add_argument("path")
    ri.add_argument("--reviewer", default="claude")

    pr = sub.add_parser("predict", help="Prédire les concepts qui montent / saturent (vagues de tendances)")
    pr.add_argument("--weeks", type=int, default=3, help="Taille des fenêtres de comparaison en semaines (défaut 3)")
    pr.add_argument("--hit", type=int, default=1000, help="Seuil de joueurs simultanés pour compter un succès")
    pr.add_argument("--json", default=None, help="Écrire aussi le résultat dans ce fichier JSON")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    conn = db.connect(args.db)

    if args.cmd == "collect":
        watch_ids = read_ids(args.watchlist) if Path(args.watchlist).exists() else []
        res = collect(conn, RobloxClient(), extra_universe_ids=[*args.universe_ids, *watch_ids],
                      extra_place_ids=args.place_ids, deep=args.deep, include_tracked=not args.no_tracked)
        print(f"Collecte #{res['run_id']} ({res['collected_at']}) : {res['games']} jeux, {res['sorts']} classements, "
              f"{len(res['errors'])} erreur(s)")
        for err in res["errors"]:
            print("  !", err, file=sys.stderr)
        return 0 if res["games"] else 1

    if args.cmd == "watch":
        client = RobloxClient()
        print(f"Collecte toutes les {args.every:g} min. Ctrl+C pour arrêter.")
        try:
            while True:
                res = collect(conn, client, deep=args.deep)
                print(f"[{now_iso()}] #{res['run_id']} : {res['games']} jeux, {len(res['errors'])} erreur(s)")
                time.sleep(args.every * 60)
        except KeyboardInterrupt:
            return 0

    if args.cmd == "crawl":
        from .crawl import crawl_forever
        conn.close()
        crawl_forever(args.db, Path(args.keywords), args.hours, args.cycle, args.snapshot_every,
                      search_pages=args.search_pages, random_batches=args.random_batches,
                      enrich_per_cycle=args.enrich, random_mode=args.random_mode)
        return 0
    if args.cmd == "snapshot":
        r = snapshot_all(conn, RobloxClient(), args.min_playing,
                         progress=lambda d, t: print(f"  {d}/{t}", end="\r", flush=True))
        print(f"\nRelevé #{r['run_id']} : {r['games']} jeux, {len(r['errors'])} erreur(s)")
        return 0
    if args.cmd == "enrich":
        from . import enrich as en_mod
        ids = en_mod.enrich_queue(conn, args.n)
        done = en_mod.enrich_games(conn, RobloxClient(), ids, time.monotonic() + 10 ** 9,
                                   progress=lambda d, t: print(f"  {d}/{t}", end="\r", flush=True))
        print(f"\n{done} jeux enrichis")
        return 0
    if args.cmd == "metrics":
        from . import metrics as m_mod
        print(f"Indicateurs calculés pour {m_mod.compute(conn)} jeux")
        return 0
    if args.cmd == "review-export":
        from . import review
        lot = review.export_batch(conn, RobloxClient(), args.n, Path(args.out), args.strategy, args.seed)
        print(f"Lot prêt : {lot}\nGrille : {Path(args.out) / 'GRILLE.md'}\n"
              f"Écris {lot / 'notes.json'} (modèle : notes_modele.json), puis : "
              f"python -m roblox_tracker review-import \"{lot / 'notes.json'}\"")
        return 0
    if args.cmd == "review-import":
        from . import metrics as m_mod
        from . import review
        k = review.import_notes(conn, args.path, args.reviewer)
        m_mod.compute(conn)
        print(f"{k} note(s) importée(s), indicateurs recalculés")
        return 0
    if args.cmd == "app":
        from . import metrics as m_mod
        from .dashboard.server import serve
        m_mod.compute(conn)
        conn.close()
        serve(args.db, args.port, not args.no_browser)
        return 0

    if args.cmd == "top":
        print_table(analysis.top_games(conn, args.by, args.n),
                    ["universe_id", "name", "genre", "playing", "visits", "favorites", "like_ratio"])
    elif args.cmd == "trends":
        print_table(analysis.trends(conn, args.hours, args.n, args.by),
                    ["name", "genre", "releves", "playing_start", "playing_now", "playing_growth_pct",
                     "visits_per_hour", "favorites_per_hour"])
    elif args.cmd == "genres":
        print_table(analysis.genres(conn),
                    ["genre", "jeux", "joueurs", "joueurs_moy_par_jeu", "like_pct_moy", "jeux_recents_6m"])
    elif args.cmd == "predict":
        from . import predict
        res = predict.predict(conn, args.weeks, args.hit)
        predict.print_report(res)
        if args.json:
            predict.save_json(res, args.json)
            print("écrit :", args.json)
    elif args.cmd == "export":
        for path in analysis.export_csv(conn, args.out):
            print("écrit :", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
