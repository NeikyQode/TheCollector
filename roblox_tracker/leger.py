"""Mode LÉGER pour un petit serveur (cron, sans root, sans service permanent).

Au lieu de collecter en continu au maximum du débit autorisé, des tâches courtes lancées par cron,
avec une pause FIXE entre deux requêtes (1 toutes les 1,5 s au maximum, jamais en parallèle) :

  python -m roblox_tracker leger releve     toutes les heures : ~3 000 jeux qui comptent (≈ 3 min)
  python -m roblox_tracker leger quotidien  1 fois par jour : nouveaux jeux (classements + recherche
                                            + sondage d'environ 300 requêtes autour des ids les plus récents)
                                            puis relevé des jeux qui ont au moins 1 joueur (≈ 30 min) ;
                                            le dimanche, relevé de TOUS les jeux (les morts aussi, ≈ 1 h 30)
  python -m roblox_tracker leger enrichir   1 fois par semaine (mercredi) : passes et badges de 600 jeux (≈ 1 h 15)

Une seule tâche à la fois (verrou) : si une tâche tourne encore, la suivante passe son tour.
Rien n'est calculé sur le serveur (indicateurs, mécaniques : c'est le PC qui le fait).
Ordre de grandeur : ~5 000 requêtes par jour en moyenne (0,06 requête/s).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import db, discovery, enrich
from .api import HostLimiter, RobloxClient
from .collector import collect, ingest_ids, now_iso, snapshot_all

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "roblox.db"
VERROU = ROOT / "data" / "leger.lock"
JOURNAL = ROOT / "data" / "leger.log"
PAUSE_S = 3.0


class ClientPoli(RobloxClient):
    """Toutes les requêtes passent par une seule file : au plus 1 requête toutes les PAUSE_S secondes."""

    def __init__(self, pause: float = PAUSE_S, **kw):
        super().__init__(**kw)
        self._global = HostLimiter(1.0 / pause)

    def get_json(self, url, params=None, lane=None):
        self._global.wait()
        return super().get_json(url, params, lane)

    def download(self, url):
        self._global.wait()
        return super().download(url)


def _log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def _verrou():
    """Verrou entre processus (Linux). Renvoie None si une autre tâche tourne."""
    import fcntl
    VERROU.parent.mkdir(parents=True, exist_ok=True)
    f = open(VERROU, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _journal_court() -> None:
    try:
        if JOURNAL.exists() and JOURNAL.stat().st_size > 5_000_000:
            JOURNAL.replace(JOURNAL.with_suffix(".old.log"))
    except OSError:
        pass


def _ids_lignes(p: Path) -> list[int]:
    if not p.exists():
        return []
    out = []
    for l in p.read_text(encoding="utf-8").splitlines():
        l = l.split("#", 1)[0].strip()
        if l.isdigit():
            out.append(int(l))
    return out


def cibles(conn, n_top: int = 2000, n_recents: int = 1000) -> list[int]:
    """Les jeux qui comptent : les plus joués + les jeux récents qui ont des joueurs + les listes de suivi."""
    dernier = """LEFT JOIN (SELECT universe_id, MAX(id) sid FROM snapshots GROUP BY universe_id) l USING(universe_id)
                 LEFT JOIN snapshots s ON s.id = l.sid"""
    top = [r[0] for r in conn.execute(
        f"SELECT g.universe_id FROM games g {dernier} ORDER BY COALESCE(s.playing,0) DESC LIMIT ?", (n_top,))]
    rec = [r[0] for r in conn.execute(
        f"""SELECT g.universe_id FROM games g {dernier}
            WHERE julianday('now') - julianday(g.created) <= 90 AND COALESCE(s.playing,0) >= 20
            ORDER BY s.playing DESC LIMIT ?""", (n_recents,))]
    suivis = _ids_lignes(ROOT / "watchlist.txt") + _ids_lignes(ROOT / "watchlist_suivi_rapide.txt")
    vus, out = set(), []
    for u in suivis + top + rec:
        if u not in vus:
            vus.add(u)
            out.append(u)
    return out


def releve(conn, client) -> str:
    ids = cibles(conn)
    errors: list[str] = []
    run_id = db.start_run(conn, now_iso(), "leger")
    found = ingest_ids(conn, client, ids, run_id, errors, icons=False)
    db.finish_run(conn, run_id, now_iso(), len(found), 0, errors)
    return f"relevé : {len(found)} / {len(ids)} jeux"


SONDE_REQUETES = 300        # budget du sondage des ids récents (≈ 15 min à 1 requête / 3 s)
SONDE_SOUS_MAX = 1_500_000  # tirage au hasard dans [plus grand id connu - SONDE_SOUS_MAX, + SONDE_AU_DESSUS]
SONDE_AU_DESSUS = 1_500_000


def sonde_recents(conn, client, run_id: int, errors: list[str], budget: int = SONDE_REQUETES,
                  deadline: float | None = None) -> dict:
    """Jeux créés ces derniers jours : ni classés ni trouvés par mot-clé, ils n'apparaissent qu'en tirant
    des ids juste sous et au-dessus du plus grand id connu (les ids sont attribués dans l'ordre de création)."""
    tot = {"probed": 0, "found": 0, "exist": 0}
    haut = conn.execute("SELECT MAX(universe_id) FROM games").fetchone()[0]
    if not haut:
        return tot
    deadline = deadline or time.monotonic() + 25 * 60
    depart = client.requests_done
    while client.requests_done - depart < budget and time.monotonic() < deadline:
        r = discovery.random_probe(conn, client, run_id, errors, deadline, batches=5, mode="uniform",
                                   lo=haut - SONDE_SOUS_MAX, hi=haut + SONDE_AU_DESSUS)
        for k in tot:
            tot[k] += r[k]
        if r["probed"] == 0:
            break  # lots refusés (429) : on n'insiste pas
    return tot


def quotidien(conn, client) -> str:
    r = collect(conn, client, deep=True, include_tracked=False)
    run_id = db.start_run(conn, now_iso(), "leger-decouverte")
    errors: list[str] = []
    kws = discovery.load_keywords(ROOT / "keywords.txt") + discovery.auto_keywords(conn, 20)
    new = discovery.search_crawl(conn, client, kws, 3, run_id, errors, time.monotonic() + 25 * 60)
    sonde = sonde_recents(conn, client, run_id, errors)
    db.finish_run(conn, run_id, now_iso(), new + sonde["found"], 0, errors)
    # Jeux sans joueur (≈ 3 sur 4) : 1 relevé par semaine suffit (le dimanche), juste pour voir s'ils renaissent.
    complet = time.localtime().tm_wday == 6
    s = snapshot_all(conn, client, min_playing=None if complet else 1, workers=1)
    return (f"découverte : {r['games']} jeux des classements, +{new} par recherche, "
            f"+{sonde['found']} par sondage des ids récents ({sonde['exist']} ids existants sur {sonde['probed']}) ; "
            f"relevé {'de tous les jeux' if complet else 'des jeux qui ont au moins 1 joueur'} : {s['games']} jeux")


def enrichir(conn, client, n: int = 600) -> str:
    ids = enrich.enrich_queue(conn, n, max_age_days=7, min_visits=1000)
    done = enrich.enrich_games(conn, client, ids, time.monotonic() + 100 * 60, workers=1)
    return f"passes et badges : {done} jeux"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="roblox_tracker leger")
    p.add_argument("tache", choices=["releve", "quotidien", "enrichir"])
    p.add_argument("--pause", type=float, default=PAUSE_S, help="secondes minimum entre deux requêtes")
    a = p.parse_args(argv)
    _journal_court()
    v = _verrou()
    if v is None:
        _log(f"{a.tache} : une autre tâche tourne encore, on passe ce tour.")
        return 0
    t0 = time.monotonic()
    conn = db.connect(DB)
    client = ClientPoli(max(a.pause, 1.0))
    try:
        res = {"releve": releve, "quotidien": quotidien, "enrichir": enrichir}[a.tache](conn, client)
    finally:
        conn.close()
        v.close()
    _log(f"{a.tache} : {res} — {client.requests_done} requêtes en {(time.monotonic() - t0) / 60:.1f} min, "
         f"{client.throttled} refus 429")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
