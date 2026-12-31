"""Collecte massive en continu : découverte, relevés, enrichissement et calcul des indicateurs.

Roblox limite chaque endpoint séparément (recherche, jeux d'un utilisateur, jeux d'un groupe, badges...).
Chaque étape tourne donc dans sa propre file, en parallèle, pendant tout le cycle : une étape lente
(ex. jeux des groupes, 30 requêtes/min) ne bloque plus les autres. Chaque file a sa propre connexion
SQLite et ne garde jamais le verrou d'écriture pendant une requête réseau.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

from . import db, discovery, enrich, metrics
from .api import RobloxClient
from .collector import collect, count_games, ingest_ids, now_iso, snapshot_all

log = logging.getLogger("roblox_tracker")


def say(msg: str) -> None:
    print(f"[{now_iso()[11:19]}] {msg}", flush=True)


def db_path_of(conn: sqlite3.Connection) -> str:
    return conn.execute("PRAGMA database_list").fetchone()[2]


def run_lanes(path: str, lanes: dict[str, Callable[[sqlite3.Connection], str]], stop: threading.Event | None = None) -> None:
    """Lance chaque file dans un thread (avec sa connexion) et attend la fin de toutes."""
    def worker(name: str, fn) -> None:
        conn = db.connect(path, check_same_thread=False)
        try:
            msg = fn(conn)
            if msg:
                say(msg)
        except Exception as e:  # une file qui plante ne doit pas arrêter les autres
            log.exception("file %s", name)
            say(f"{name} : erreur {e!r} (les autres étapes continuent)")
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(n, f), name=n, daemon=True) for n, f in lanes.items()]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive():  # join par petits pas : Ctrl+C reste réactif sous Windows
            t.join(0.5)


def crawl_cycle(conn: sqlite3.Connection, client: RobloxClient, keywords: list[str], cycle_minutes: float = 30,
                search_pages: int = 10, random_batches: int = 300, enrich_per_cycle: int = 3000,
                auto_kw: int = 40, random_mode: str = "neighbors") -> dict:
    """Un cycle : toutes les étapes en parallèle jusqu'à l'échéance ; ce qui n'est pas fini reprend au cycle suivant."""
    t_start = time.monotonic()
    deadline = t_start + cycle_minutes * 60 * 0.97
    path = db_path_of(conn)
    run_id = db.start_run(conn, now_iso(), "crawl")
    errors: list[str] = []  # list.append est thread-safe
    n0 = count_games(conn)
    req0, thr0 = client.requests_done, getattr(client, "throttled", 0)

    def discover(c):
        r = collect(c, client, deep=True, include_tracked=False)
        say(f"Découvrir : {r['games']} jeux dans {r['sorts']} classements")
        kws = keywords + discovery.auto_keywords(c, auto_kw)
        new = discovery.search_crawl(c, client, kws, search_pages, run_id, errors, deadline)
        return f"Recherche : +{new} nouveaux jeux"

    def creators_users(c):
        new = discovery.creator_crawl(c, client, run_id, errors, deadline, creator_type="User", until_deadline=True)
        return f"Créateurs (utilisateurs) : +{new} nouveaux jeux"

    def creators_groups(c):
        new = discovery.creator_crawl(c, client, run_id, errors, deadline, creator_type="Group", until_deadline=True)
        return f"Créateurs (groupes) : +{new} nouveaux jeux"

    def random_ids(c):
        pr = discovery.random_probe(c, client, run_id, errors, deadline, batches=random_batches, mode=random_mode)
        return (f"Échantillon aléatoire ({pr['mode']}) : {pr['found']} jeux visités gardés / {pr['exist']} IDs "
                f"existants / {pr['probed']} IDs testés")

    def info_users(c):
        return f"Infos créateurs (utilisateurs) : {discovery.creator_info(c, client, errors, deadline, 5000, 'User')}"

    def info_groups(c):
        return f"Infos créateurs (groupes) : {discovery.creator_info(c, client, errors, deadline, 1000, 'Group')}"

    def enrichment(c):
        queue = enrich.enrich_queue(c, enrich_per_cycle)
        done = enrich.enrich_games(c, client, queue, deadline)
        return f"Enrichissement (passes, badges, médias) : {done} jeux"

    lanes = {"découverte": discover, "créateurs-utilisateurs": creators_users,
             "créateurs-groupes": creators_groups, "aléatoire": random_ids,
             "infos-utilisateurs": info_users, "infos-groupes": info_groups,
             "enrichissement": enrichment}
    if n0 == 0:  # base vide : il faut d'abord des jeux pour avoir des créateurs, des graines, etc.
        run_lanes(path, {"découverte": lanes.pop("découverte")})
    run_lanes(path, lanes)

    m = metrics.compute(conn)
    try:  # bibliothèque de mécaniques : recalcul automatique, ne bloque jamais la collecte
        from . import mecaniques
        res_m = mecaniques.mettre_a_jour(conn)
        say(f"Mécaniques recalculées ({res_m.get('jeux')} jeux, {res_m.get('duree_s')} s)"
            + (" : " + " ; ".join(res_m["changements"][:5]) if res_m.get("changements") else ""))
    except Exception as e:  # noqa: BLE001
        say(f"Mécaniques : calcul ignoré ({e})")
    total = count_games(conn)
    minutes = max((time.monotonic() - t_start) / 60, 1e-6)
    req = client.requests_done - req0
    say(f"Indicateurs recalculés pour {m} jeux. Base : {total} jeux (+{total - n0} ce cycle, "
        f"{(total - n0) / minutes:.0f}/min). {req} requêtes ce cycle ({req / minutes / 60:.1f}/s), "
        f"{getattr(client, 'throttled', 0) - thr0} refus 429")
    db.finish_run(conn, run_id, now_iso(), total - n0, 0, errors)
    if errors:
        say(f"{len(errors)} erreur(s) non bloquante(s), détail dans la table runs")
    return {"new": total - n0, "total": total, "errors": len(errors)}


class BackgroundSnapshot:
    """Relevé complet de tous les jeux connus, en tâche de fond pendant que la découverte continue."""

    def __init__(self, path: str, client: RobloxClient):
        self.path, self.client = path, client
        self.thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> None:
        def job():
            conn = db.connect(self.path, check_same_thread=False)
            try:
                t0 = time.monotonic()
                say("Relevé complet lancé en arrière-plan (joueurs, visites, favoris)...")
                r = snapshot_all(conn, self.client)
                say(f"Relevé terminé : {r['games']} jeux en {(time.monotonic() - t0) / 60:.0f} min")
            except Exception as e:
                log.exception("relevé")
                say(f"Relevé interrompu : {e!r}")
            finally:
                conn.close()

        self.thread = threading.Thread(target=job, name="relevé", daemon=True)
        self.thread.start()


class FastWatch:
    """Suivi rapproché : les jeux de watchlist.txt et watchlist_suivi_rapide.txt sont relevés toutes les N minutes (défaut 10),
    pour voir en quelques jours qui monte vraiment, sans attendre le relevé complet."""

    def __init__(self, path: str, client: RobloxClient, watchlists: list[Path], every_minutes: float = 10):
        self.path, self.client, self.watchlists, self.every = path, client, watchlists, every_minutes
        self.stop = threading.Event()

    def ids(self) -> list[int]:
        out: list[int] = []
        for wl in self.watchlists:
            if not wl.exists():
                continue
            for line in wl.read_text(encoding="utf-8").splitlines():
                line = line.split("#", 1)[0].strip()
                if line.isdigit() and int(line) not in out:
                    out.append(int(line))
        return out

    def start(self) -> None:
        def job():
            conn = db.connect(self.path, check_same_thread=False)
            try:
                while not self.stop.is_set():
                    ids = self.ids()
                    if ids:
                        try:
                            errors: list[str] = []
                            run_id = db.start_run(conn, now_iso(), "watch")
                            found = ingest_ids(conn, self.client, ids, run_id, errors, icons=False)
                            db.finish_run(conn, run_id, now_iso(), len(found), 0, errors)
                        except Exception:
                            log.exception("suivi rapproché")
                    self.stop.wait(self.every * 60)
            finally:
                conn.close()

        if self.ids():
            say(f"Suivi rapproché : {len(self.ids())} jeux des listes de suivi relevés toutes les {self.every:g} min.")
            threading.Thread(target=job, name="suivi", daemon=True).start()


def crawl_forever(db_path: str, keywords_file: Path, hours: float | None, cycle_minutes: float,
                  snapshot_every_hours: float, **kw) -> None:
    conn = db.connect(db_path)
    client = RobloxClient()
    snap = BackgroundSnapshot(db_path, client)
    root = Path(db_path).resolve().parent.parent
    FastWatch(db_path, client, [root / "watchlist.txt", root / "watchlist_suivi_rapide.txt"]).start()
    end = time.monotonic() + hours * 3600 if hours else None
    last_snap = time.monotonic()  # le 1er cycle relève déjà les jeux trouvés
    cycle = 0
    say("Collecte massive lancée (étapes en parallèle). Ctrl+C pour arrêter (tout est enregistré au fur et à mesure).")
    try:
        while end is None or time.monotonic() < end:
            minutes = cycle_minutes
            if end is not None:
                # le dernier cycle ne dépasse pas la durée demandée (--hours)
                minutes = min(cycle_minutes, (end - time.monotonic()) / 60)
                if minutes < 1:
                    break
            cycle += 1
            say(f"--- Cycle {cycle} ---")
            if not snap.running and time.monotonic() - last_snap > snapshot_every_hours * 3600:
                snap.start()
                last_snap = time.monotonic()
            keywords = discovery.load_keywords(keywords_file)
            crawl_cycle(conn, client, keywords, minutes, **kw)
        while snap.running:
            snap.thread.join(0.5)
    except KeyboardInterrupt:
        say("Arrêt demandé, base enregistrée.")
