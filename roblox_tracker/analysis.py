"""Requêtes d'analyse de base sur l'historique."""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

LATEST_RUN = "(SELECT MAX(run_id) FROM snapshots)"


def top_games(conn: sqlite3.Connection, by: str = "playing", limit: int = 20) -> list[sqlite3.Row]:
    cols = {"playing", "visits", "favorites", "like_ratio", "up_votes"}
    if by not in cols:
        raise ValueError(f"--by doit être parmi {sorted(cols)}")
    return conn.execute(
        f"""SELECT g.universe_id, g.name, g.creator_name, COALESCE(NULLIF(g.genre_l1,''), g.genre) AS genre,
                   s.playing, s.visits, s.favorites, s.like_ratio, g.created, g.updated
            FROM snapshots s JOIN games g USING(universe_id)
            WHERE s.run_id = {LATEST_RUN}
            ORDER BY s.{by} IS NULL, s.{by} DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def trends(conn: sqlite3.Connection, hours: float = 24, limit: int = 20, by: str = "visits_per_hour") -> list[sqlite3.Row]:
    """Croissance entre le premier et le dernier relevé de la fenêtre."""
    order = {"visits_per_hour", "favorites_per_hour", "playing_delta", "playing_growth_pct"}
    if by not in order:
        raise ValueError(f"--by doit être parmi {sorted(order)}")
    return conn.execute(
        f"""
        WITH win AS (
            SELECT * FROM snapshots
            WHERE julianday(collected_at) >= (SELECT MAX(julianday(collected_at)) FROM snapshots) - ? / 24.0
        ),
        bounds AS (
            SELECT universe_id, MIN(collected_at) AS t0, MAX(collected_at) AS t1, COUNT(*) AS n,
                   AVG(playing) AS avg_playing
            FROM win GROUP BY universe_id HAVING n >= 2
        )
        SELECT g.universe_id, g.name, COALESCE(NULLIF(g.genre_l1,''), g.genre) AS genre, b.n AS releves,
               a.playing AS playing_start, z.playing AS playing_now,
               (z.playing - a.playing) AS playing_delta,
               ROUND(100.0 * (z.playing - a.playing) / MAX(a.playing, 1), 1) AS playing_growth_pct,
               ROUND((z.visits - a.visits) / MAX((julianday(b.t1) - julianday(b.t0)) * 24, 0.01)) AS visits_per_hour,
               ROUND((z.favorites - a.favorites) / MAX((julianday(b.t1) - julianday(b.t0)) * 24, 0.01)) AS favorites_per_hour,
               ROUND(b.avg_playing) AS avg_playing
        FROM bounds b
        JOIN win a ON a.universe_id = b.universe_id AND a.collected_at = b.t0
        JOIN win z ON z.universe_id = b.universe_id AND z.collected_at = b.t1
        JOIN games g ON g.universe_id = b.universe_id
        ORDER BY {by} IS NULL, {by} DESC LIMIT ?
        """,
        (float(hours), limit),
    ).fetchall()


def genres(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Vue par genre sur la dernière collecte : offre (nb de jeux) vs demande (joueurs)."""
    return conn.execute(
        f"""SELECT COALESCE(NULLIF(g.genre_l1,''), NULLIF(g.genre,''), 'Inconnu') AS genre,
                   COUNT(*) AS jeux,
                   SUM(s.playing) AS joueurs,
                   ROUND(AVG(s.playing)) AS joueurs_moy_par_jeu,
                   ROUND(AVG(s.like_ratio) * 100, 1) AS like_pct_moy,
                   SUM(CASE WHEN g.created >= date('now', '-180 days') THEN 1 ELSE 0 END) AS jeux_recents_6m
            FROM snapshots s JOIN games g USING(universe_id)
            WHERE s.run_id = {LATEST_RUN}
            GROUP BY 1 ORDER BY joueurs DESC""",
    ).fetchall()


def export_csv(conn: sqlite3.Connection, out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    queries = {
        "games.csv": "SELECT * FROM games ORDER BY universe_id",
        "snapshots.csv": "SELECT * FROM snapshots ORDER BY collected_at, universe_id",
        "sort_appearances.csv": "SELECT * FROM sort_appearances ORDER BY collected_at, sort_id, position",
        "latest.csv": f"""SELECT g.universe_id, g.root_place_id, g.name, g.creator_name,
                                 COALESCE(NULLIF(g.genre_l1,''), g.genre) AS genre, g.genre_l2,
                                 s.collected_at, s.playing, s.visits, s.favorites, s.up_votes,
                                 s.down_votes, s.like_ratio, g.max_players, g.created, g.updated
                          FROM snapshots s JOIN games g USING(universe_id)
                          WHERE s.run_id = {LATEST_RUN} ORDER BY s.playing DESC""",
    }
    for name, q in queries.items():
        cur = conn.execute(q)
        path = out / name
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur.fetchall())
        written.append(path)
    return written
