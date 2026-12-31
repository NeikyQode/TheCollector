"""Indicateurs calculés par jeu : qualité, rétention, monétisation.

Roblox ne publie ni la rétention (D1/D7) ni le temps de jeu : ce sont des approximations
construites à partir des données publiques. Les scores sont des rangs centiles (0-100) parmi
les jeux comparables (au moins 1 000 visites), donc relatifs à ta base.

- like_wilson        : borne basse du % de likes (pénalise les jeux avec peu de votes)
- fav_per_1k_visits  : favoris pour 1 000 visites. Un favori = envie de revenir.
- ccu_per_1m_visits  : joueurs connectés pour 1 M de visites. Haut = jeu encore vivant / sessions longues.
- new_players_day    : obtentions sur 24 h du badge le plus obtenu (souvent le badge "Bienvenue") ≈ nouveaux joueurs/jour
- returning_share    : 1 - nouveaux joueurs / visites par jour. Part estimée des visites faites par des joueurs qui reviennent.
- badge_2nd_ratio    : part des joueurs qui obtiennent le 2e badge le plus courant (progression)
- updates_seen       : nb de mises à jour vues pendant le suivi
"""
from __future__ import annotations

import bisect
import math
import sqlite3
from datetime import datetime, timezone

from .collector import now_iso


def wilson_lower(up: int | None, down: int | None, z: float = 1.96) -> float | None:
    if up is None or down is None:
        return None
    n = up + down
    if n == 0:
        return None
    p = up / n
    return (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def _days_since(iso: str | None, now: datetime) -> float | None:
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max((now - d).total_seconds() / 86400, 0.0)


class Pct:
    """Rang centile d'une valeur dans une distribution de référence."""

    def __init__(self, values):
        self.v = sorted(x for x in values if x is not None)

    def __call__(self, x, invert: bool = False):
        if x is None or not self.v:
            return None
        p = 100.0 * bisect.bisect_right(self.v, x) / len(self.v)
        return 100.0 - p if invert else p


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


QUERY = """
WITH last AS (SELECT universe_id, MAX(id) AS sid FROM snapshots GROUP BY universe_id),
w AS (SELECT universe_id, MIN(id) AS id0, MAX(id) AS id1, MAX(playing) AS peak, AVG(playing) AS avgp, COUNT(*) AS n
      FROM snapshots WHERE julianday(collected_at) >= julianday('now') - 7 GROUP BY universe_id),
upd AS (SELECT universe_id, COUNT(DISTINCT updated) AS nu FROM snapshots GROUP BY universe_id),
rs AS (SELECT DISTINCT universe_id FROM game_sources WHERE source='random')
SELECT g.universe_id, g.created, g.updated, LENGTH(COALESCE(g.description,'')) AS desc_len,
       g.creator_type, g.creator_id,
       s.playing, s.visits, s.favorites, s.up_votes, s.down_votes, s.like_ratio,
       w.peak, w.avgp, w.n,
       a.visits AS v0, a.collected_at AS t0, z.visits AS v1, z.collected_at AS t1,
       upd.nu,
       e.n_passes, e.price_median, e.price_max, e.n_badges, e.badge_top_awarded_day, e.badge_2nd_ratio,
       e.badge_median_ratio, e.n_media, e.n_videos, e.has_discord, e.n_social,
       c.games_public, c.member_count, c.created AS creator_created,
       (rs.universe_id IS NOT NULL) AS in_random,
       dr.design_score
FROM games g
JOIN last ON last.universe_id = g.universe_id
JOIN snapshots s ON s.id = last.sid
LEFT JOIN w ON w.universe_id = g.universe_id
LEFT JOIN snapshots a ON a.id = w.id0
LEFT JOIN snapshots z ON z.id = w.id1
LEFT JOIN upd ON upd.universe_id = g.universe_id
LEFT JOIN enrich e ON e.universe_id = g.universe_id
LEFT JOIN creators c ON c.creator_type = g.creator_type AND c.creator_id = g.creator_id
LEFT JOIN rs ON rs.universe_id = g.universe_id
LEFT JOIN design_reviews dr ON dr.universe_id = g.universe_id
"""


def compute(conn: sqlite3.Connection) -> int:
    now = datetime.now(timezone.utc)
    rows = conn.execute(QUERY).fetchall()
    out = []
    for r in rows:
        visits = r["visits"] or 0
        age = _days_since(r["created"], now)
        vpd_recent = None
        if r["v0"] is not None and r["v1"] is not None and r["t0"] and r["t1"]:
            span = (_days_since(r["t0"], now) or 0) - (_days_since(r["t1"], now) or 0)
            if span >= 3 / 24:  # au moins 3 h entre deux relevés
                vpd_recent = max(r["v1"] - r["v0"], 0) / span
        new_day = r["badge_top_awarded_day"]
        returning = None
        if new_day is not None and vpd_recent and vpd_recent > 50:
            returning = round(min(max(1 - new_day / vpd_recent, 0.0), 1.0), 3)
        out.append({
            "universe_id": r["universe_id"],
            "playing": r["playing"], "visits": r["visits"], "favorites": r["favorites"],
            "up_votes": r["up_votes"], "down_votes": r["down_votes"], "like_ratio": r["like_ratio"],
            "like_wilson": wilson_lower(r["up_votes"], r["down_votes"]),
            "fav_per_1k_visits": round(1000 * (r["favorites"] or 0) / visits, 3) if visits else None,
            "votes_per_1k_visits": round(1000 * ((r["up_votes"] or 0) + (r["down_votes"] or 0)) / visits, 3) if visits else None,
            "ccu_per_1m_visits": round(1e6 * (r["playing"] or 0) / visits, 2) if visits else None,
            "age_days": round(age, 1) if age is not None else None,
            "days_since_update": round(_days_since(r["updated"], now) or 0, 1) if r["updated"] else None,
            "updates_seen": max((r["nu"] or 1) - 1, 0),
            "visits_per_day": round(visits / max(age, 1), 1) if age is not None else None,
            "visits_per_day_recent": round(vpd_recent, 1) if vpd_recent is not None else None,
            "new_players_day": new_day, "returning_share": returning,
            "playing_peak": r["peak"], "playing_avg": round(r["avgp"], 1) if r["avgp"] is not None else None,
            "n_snapshots": r["n"],
            "n_passes": r["n_passes"], "price_median": r["price_median"], "price_max": r["price_max"],
            "n_badges": r["n_badges"], "badge_2nd_ratio": r["badge_2nd_ratio"], "badge_median_ratio": r["badge_median_ratio"],
            "n_media": r["n_media"], "n_videos": r["n_videos"], "has_discord": r["has_discord"], "n_social": r["n_social"],
            "desc_len": r["desc_len"],
            "creator_games": r["games_public"], "creator_members": r["member_count"],
            "creator_age_days": _days_since(r["creator_created"], now),
            "in_random_sample": int(bool(r["in_random"])),
            "design_score": r["design_score"],  # note de conception (revue humaine / Claude), pas un centile
        })

    ref = [m for m in out if (m["visits"] or 0) >= 1000]
    P = {k: Pct(m[k] for m in ref) for k in (
        "like_wilson", "fav_per_1k_visits", "days_since_update", "n_media", "desc_len", "n_badges",
        "returning_share", "badge_2nd_ratio", "badge_median_ratio", "ccu_per_1m_visits", "votes_per_1k_visits",
        "n_passes", "price_median", "updates_seen")}
    for m in out:
        m["quality_score"] = m["retention_score"] = m["monetization_score"] = None
        if (m["visits"] or 0) < 1000:
            continue
        m["quality_score"] = _mean([
            P["like_wilson"](m["like_wilson"]),
            P["like_wilson"](m["like_wilson"]),  # compte double : l'avis des joueurs pèse le plus
            P["fav_per_1k_visits"](m["fav_per_1k_visits"]),
            P["days_since_update"](m["days_since_update"], invert=True),
            P["n_media"](m["n_media"]),
            P["desc_len"](m["desc_len"]),
            P["updates_seen"](m["updates_seen"]) if m["n_snapshots"] and m["n_snapshots"] > 5 else None,
        ])
        m["retention_score"] = _mean([
            P["returning_share"](m["returning_share"]),
            P["badge_2nd_ratio"](m["badge_2nd_ratio"]),
            P["badge_median_ratio"](m["badge_median_ratio"]),
            P["fav_per_1k_visits"](m["fav_per_1k_visits"]),
            P["ccu_per_1m_visits"](m["ccu_per_1m_visits"]),
        ])
        m["monetization_score"] = _mean([
            P["n_passes"](m["n_passes"]) if m["n_passes"] is not None else None,
            P["price_median"](m["price_median"]) if m["price_median"] is not None else (0.0 if m["n_passes"] == 0 else None),
        ])

    ts = now_iso()
    cols = list(out[0].keys()) + ["computed_at"] if out else []
    conn.execute("DELETE FROM metrics")
    if out:
        conn.executemany(
            f"INSERT INTO metrics({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            [tuple(m[c] for c in cols[:-1]) + (ts,) for m in out],
        )
    conn.commit()
    return len(out)
