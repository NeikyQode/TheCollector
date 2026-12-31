"""Relevés : récupère détails + votes + icônes pour une liste de jeux et les enregistre."""
from __future__ import annotations

import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from itertools import islice
from typing import Callable, Iterable

from . import db
from .api import BATCH_SIZE, RobloxAPIError, RobloxClient, chunked

log = logging.getLogger("roblox_tracker")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ingest_ids(
    conn: sqlite3.Connection,
    client: RobloxClient,
    ids: Iterable[int],
    run_id: int,
    errors: list[str],
    source: str | None = None,
    detail: str | None = None,
    icons: bool = True,
    progress: Callable[[int, int], None] | None = None,
    keep: Callable[[dict], bool] | None = None,
    stats: dict | None = None,
    lane: str | None = None,
    workers: int = 1,
) -> set[int]:
    """Détails + votes (+ icônes) par lots de 50, écrits au fur et à mesure. Renvoie les IDs enregistrés.

    keep : filtre optionnel (ex. ignorer les places vides jamais visitées) ; stats["exist"] reçoit le nb
    d'IDs qui existent avant filtrage. workers > 1 : plusieurs lots téléchargés en parallèle (le limiteur
    de débit reste commun), l'écriture en base reste dans le thread appelant."""
    ids = sorted(set(int(i) for i in ids))
    found: set[int] = set()
    done = 0

    def fetch(batch: list[int]) -> tuple[list[int], list[dict], int, dict, dict, list[str]]:
        errs: list[str] = []
        games = client.get_games(batch, errs, lane=lane)
        n_exist = len(games)
        if keep:
            games = [g for g in games if keep(g)]
        votes: dict = {}
        icon_map: dict = {}
        if games:
            gids = [int(g["id"]) for g in games]
            votes = client.get_votes(gids, errs, lane=lane)
            icon_map = client.get_icons(gids, errs, lane=lane) if icons else {}
        return batch, games, n_exist, votes, icon_map, errs

    def store(res) -> None:
        nonlocal done
        batch, games, n_exist, votes, icon_map, errs = res
        errors.extend(errs)
        if stats is not None:
            stats["exist"] = stats.get("exist", 0) + n_exist
        ts = now_iso()
        for g in games:
            uid = int(g["id"])
            db.upsert_game(conn, g, ts)
            db.insert_snapshot(conn, run_id, g, votes.get(uid), ts)
            if uid in icon_map:
                conn.execute("UPDATE games SET icon_url=? WHERE universe_id=?", (icon_map[uid], uid))
            if source:
                db.add_source(conn, uid, source, detail, ts)
            found.add(uid)
        if games:
            conn.commit()
        done += len(batch)
        if progress:
            progress(done, len(ids))

    batches = list(chunked(ids, BATCH_SIZE * 4))
    if workers <= 1 or len(batches) <= 1:
        for b in batches:
            store(fetch(b))
        return found
    with ThreadPoolExecutor(max_workers=workers) as pool:
        it = iter(batches)
        futures = {pool.submit(fetch, b) for b in islice(it, workers * 2)}
        while futures:
            fut = next(as_completed(futures))
            futures.remove(fut)
            store(fut.result())
            nxt = next(it, None)
            if nxt is not None:
                futures.add(pool.submit(fetch, nxt))
    return found


def unknown_ids(conn: sqlite3.Connection, ids: Iterable[int]) -> set[int]:
    """IDs pas encore en base (sans recharger toute la table)."""
    ids = list({int(i) for i in ids})
    have: set[int] = set()
    for b in chunked(ids, 500):
        have.update(r[0] for r in conn.execute(
            f"SELECT universe_id FROM games WHERE universe_id IN ({','.join('?' * len(b))})", b))
    return set(ids) - have


def count_games(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]


def known_ids(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute("SELECT universe_id FROM games")}


def snapshot_all(conn: sqlite3.Connection, client: RobloxClient, min_playing: int | None = None,
                 limit: int | None = None, progress=None, workers: int = 4) -> dict:
    """Nouveau relevé (joueurs, visites, favoris, votes) des jeux déjà en base."""
    ts = now_iso()
    run_id = db.start_run(conn, ts, "snapshot")
    errors: list[str] = []
    q = """SELECT g.universe_id FROM games g
           LEFT JOIN (SELECT universe_id, MAX(id) AS sid FROM snapshots GROUP BY universe_id) l USING(universe_id)
           LEFT JOIN snapshots s ON s.id = l.sid"""
    params: list = []
    if min_playing is not None:
        q += " WHERE COALESCE(s.playing, 0) >= ?"
        params.append(min_playing)
    q += " ORDER BY COALESCE(s.playing, 0) DESC"
    if limit:
        q += f" LIMIT {int(limit)}"
    ids = [r[0] for r in conn.execute(q, params)]
    found = ingest_ids(conn, client, ids, run_id, errors, icons=False, progress=progress, workers=workers)
    db.finish_run(conn, run_id, now_iso(), len(found), 0, errors)
    return {"run_id": run_id, "games": len(found), "errors": errors}


def _games_of_sort(sort: dict) -> list[dict]:
    return [g for g in (sort.get("games") or []) if isinstance(g, dict) and g.get("universeId")]


def collect(
    conn: sqlite3.Connection,
    client: RobloxClient | None = None,
    extra_universe_ids: Iterable[int] = (),
    extra_place_ids: Iterable[int] = (),
    deep: bool = False,
    max_sort_pages: int = 3,
    include_tracked: bool = True,
) -> dict:
    """Collecte rapide : classements Découvrir + jeux suivis."""
    client = client or RobloxClient()
    ts = now_iso()
    run_id = db.start_run(conn, ts, "collect")
    errors: list[str] = []

    sorts: list[tuple[str, str, list[int]]] = []
    try:
        for s in client.get_sorts(max_pages=max_sort_pages):
            sort_id = s.get("sortId") or s.get("sortDisplayName") or "?"
            name = s.get("sortDisplayName") or sort_id
            games = _games_of_sort(s)
            if deep and s.get("contentType", "Games") == "Games":
                try:
                    more = client.get_sort_content(sort_id)
                    if more:
                        games = [g for g in more if g.get("universeId")]
                except RobloxAPIError as e:
                    errors.append(f"get-sort-content {sort_id} : {e}")
            ids = [int(g["universeId"]) for g in games]
            if ids:
                sorts.append((sort_id, name, ids))
    except RobloxAPIError as e:
        errors.append(f"get-sorts : {e}")

    explore_ids = {u for _, _, lst in sorts for u in lst}
    watch_ids = {int(u) for u in extra_universe_ids}
    for pid in extra_place_ids:
        try:
            uid = client.place_to_universe(int(pid))
            if uid:
                watch_ids.add(uid)
        except RobloxAPIError as e:
            errors.append(f"place {pid} : {e}")
    tracked = known_ids(conn) if include_tracked else set()

    found = ingest_ids(conn, client, explore_ids, run_id, errors, source="explore")
    found |= ingest_ids(conn, client, watch_ids - found, run_id, errors, source="watch")
    found |= ingest_ids(conn, client, tracked - found, run_id, errors, icons=False, workers=3)

    for sort_id, name, lst in sorts:
        for pos, uid in enumerate(lst, start=1):
            if uid in found:
                db.insert_sort_appearance(conn, run_id, ts, sort_id, name, pos, uid)
    conn.commit()
    db.finish_run(conn, run_id, now_iso(), len(found), len(sorts), errors)
    for e in errors:
        log.warning(e)
    return {"run_id": run_id, "collected_at": ts, "games": len(found), "sorts": len(sorts), "errors": errors}
