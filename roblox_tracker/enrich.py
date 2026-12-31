"""Enrichissement par jeu : game passes, badges, médias, liens sociaux (requêtes en parallèle)."""
from __future__ import annotations

import json
import logging
import sqlite3
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .api import RobloxAPIError, RobloxClient
from .collector import now_iso

log = logging.getLogger("roblox_tracker")


def fetch_one(client: RobloxClient, uid: int) -> dict:
    res: dict = {"uid": uid, "errors": []}
    for key, fn in (("passes", client.game_passes), ("badges", client.badges),
                    ("media", client.media), ("social", client.social_links)):
        try:
            res[key] = fn(uid)
        except RobloxAPIError as e:
            res[key] = None
            res["errors"].append(f"{key}: {e}"[:200])
    return res


def summarize(res: dict) -> dict:
    passes = res.get("passes") or []
    prices = [p["price"] for p in passes if p.get("price")]
    badges = [b for b in (res.get("badges") or []) if b.get("awarded") is not None]
    awarded = sorted((b["awarded"] for b in badges), reverse=True)
    top = awarded[0] if awarded else None
    top_day = None
    if badges:
        top_day = max(badges, key=lambda b: b["awarded"]).get("awarded_day")
    media = res.get("media") or []
    social = res.get("social") or []
    types = sorted({(s.get("type") or "").lower() for s in social if s.get("type")})
    return {
        "n_passes": len(passes) if res.get("passes") is not None else None,
        "n_passes_for_sale": sum(1 for p in passes if p.get("price")),
        "price_min": min(prices) if prices else None,
        "price_median": statistics.median(prices) if prices else None,
        "price_max": max(prices) if prices else None,
        "n_badges": len(res.get("badges") or []) if res.get("badges") is not None else None,
        "badge_top_awarded": top,
        "badge_top_awarded_day": top_day,
        # part des joueurs qui obtiennent le 2e badge le plus courant (progression / retour)
        "badge_2nd_ratio": round(awarded[1] / top, 4) if top and len(awarded) > 1 else None,
        "badge_median_ratio": round(statistics.median(awarded[1:]) / top, 4) if top and len(awarded) > 2 else None,
        "n_media": len(media) if res.get("media") is not None else None,
        "n_videos": sum(1 for m in media if "video" in str(m.get("assetType", "")).lower()),
        "n_social": len(social) if res.get("social") is not None else None,
        "has_discord": (int(any("discord" in t for t in types)) if res.get("social") is not None else None),
        "social_types": ",".join(types) or None,
    }


def save(conn: sqlite3.Connection, res: dict) -> None:
    uid = res["uid"]
    s = summarize(res)
    if res.get("passes") is not None:
        conn.execute("DELETE FROM passes WHERE universe_id=?", (uid,))
        conn.executemany("INSERT OR REPLACE INTO passes VALUES (?,?,?,?,?,?)",
                         [(uid, p["id"], p.get("name"), p.get("price"), int(bool(p.get("for_sale"))), p.get("created"))
                          for p in res["passes"] if p.get("id")])
    if res.get("badges") is not None:
        conn.execute("DELETE FROM badges WHERE universe_id=?", (uid,))
        conn.executemany("INSERT OR REPLACE INTO badges VALUES (?,?,?,?,?,?,?,?)",
                         [(uid, b["id"], b.get("name"), int(bool(b.get("enabled"))), b.get("created"), b.get("awarded"),
                           b.get("awarded_day"), b.get("win_rate")) for b in res["badges"] if b.get("id")])
    conn.execute(
        """INSERT OR REPLACE INTO enrich(universe_id, enriched_at, n_passes, n_passes_for_sale, price_min, price_median,
               price_max, n_badges, badge_top_awarded, badge_top_awarded_day, badge_2nd_ratio, badge_median_ratio,
               n_media, n_videos, n_social, has_discord, social_types, errors)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (uid, now_iso(), s["n_passes"], s["n_passes_for_sale"], s["price_min"], s["price_median"], s["price_max"],
         s["n_badges"], s["badge_top_awarded"], s["badge_top_awarded_day"], s["badge_2nd_ratio"], s["badge_median_ratio"],
         s["n_media"], s["n_videos"], s["n_social"], s["has_discord"], s["social_types"],
         json.dumps(res["errors"], ensure_ascii=False) if res["errors"] else None),
    )


def enrich_queue(conn: sqlite3.Connection, limit: int, max_age_days: float = 7, min_visits: int = 0) -> list[int]:
    """Jeux à enrichir : jamais faits d'abord (échantillon aléatoire en priorité, puis par joueurs), puis les plus anciens."""
    rows = conn.execute(
        """SELECT g.universe_id FROM games g
           LEFT JOIN enrich e USING(universe_id)
           LEFT JOIN (SELECT universe_id, MAX(id) sid FROM snapshots GROUP BY universe_id) l USING(universe_id)
           LEFT JOIN snapshots s ON s.id = l.sid
           LEFT JOIN (SELECT DISTINCT universe_id, 1 AS r FROM game_sources WHERE source='random') rs USING(universe_id)
           WHERE COALESCE(s.visits, 0) >= ?
             AND (e.enriched_at IS NULL OR julianday('now') - julianday(e.enriched_at) > ?)
           ORDER BY (e.enriched_at IS NOT NULL), COALESCE(rs.r, 0) DESC, COALESCE(s.playing, 0) DESC
           LIMIT ?""", (min_visits, max_age_days, limit)).fetchall()
    return [r[0] for r in rows]


def enrich_games(conn: sqlite3.Connection, client: RobloxClient, ids: list[int], deadline: float,
                 workers: int = 8, progress=None) -> int:
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        it = iter(ids)
        futures = set()
        for _ in range(workers * 2):
            uid = next(it, None)
            if uid is None:
                break
            futures.add(pool.submit(fetch_one, client, uid))
        while futures:
            fut = next(as_completed(futures))
            futures.remove(fut)
            try:
                save(conn, fut.result())
                done += 1
            except Exception as e:  # ne jamais arrêter la file pour un jeu
                log.warning("enrichissement : %s", e)
            conn.commit()  # pas de verrou d'écriture gardé pendant qu'on attend le réseau
            if progress and done % 25 == 0:
                progress(done, len(ids))
            if time.monotonic() < deadline:
                uid = next(it, None)
                if uid is not None:
                    futures.add(pool.submit(fetch_one, client, uid))
    conn.commit()
    return done
