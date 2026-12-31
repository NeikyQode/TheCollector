"""Stockage SQLite avec historique horodaté.

Tables principales :
- games            : fiche du jeu (nom, créateur, genre, dates, icône...)
- game_sources     : par quel(s) moyen(s) le jeu a été découvert (explore, search, creator, random, watch)
- snapshots        : une ligne par jeu et par relevé (joueurs, visites, favoris, votes)
- sort_appearances : position dans les classements Découvrir
- passes / badges  : game passes (prix) et badges (nb d'obtentions) de chaque jeu
- enrich           : résumé de l'enrichissement par jeu (monétisation, badges, médias, réseaux)
- creators         : utilisateurs et groupes créateurs (ancienneté, membres, nb de jeux)
- search_state     : avancement de la recherche par mot-clé
- id_probes        : échantillonnage aléatoire d'IDs (pour estimer la vraie population)
- metrics          : indicateurs calculés (qualité, rétention, monétisation, conception) pour le tableau de bord
- design_reviews   : notes de conception 0-100 (DA, concept, accroche, rétention, monétisation, finition)
- runs             : journal des collectes
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS games (
    universe_id     INTEGER PRIMARY KEY,
    root_place_id   INTEGER,
    name            TEXT,
    description     TEXT,
    creator_id      INTEGER,
    creator_name    TEXT,
    creator_type    TEXT,
    creator_verified INTEGER,
    genre           TEXT,
    genre_l1        TEXT,
    genre_l2        TEXT,
    max_players     INTEGER,
    price           INTEGER,
    avatar_type     TEXT,
    created         TEXT,
    updated         TEXT,
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS game_sources (
    universe_id INTEGER NOT NULL,
    source      TEXT NOT NULL,
    detail      TEXT,
    first_at    TEXT NOT NULL,
    PRIMARY KEY (universe_id, source)
);
CREATE INDEX IF NOT EXISTS idx_src_source ON game_sources(source);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    kind        TEXT,
    n_games     INTEGER DEFAULT 0,
    n_sorts     INTEGER DEFAULT 0,
    errors      TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL,
    universe_id  INTEGER NOT NULL,
    collected_at TEXT NOT NULL,
    playing      INTEGER,
    visits       INTEGER,
    favorites    INTEGER,
    up_votes     INTEGER,
    down_votes   INTEGER,
    like_ratio   REAL,
    updated      TEXT
);
CREATE INDEX IF NOT EXISTS idx_snap_game_time ON snapshots(universe_id, collected_at);
CREATE INDEX IF NOT EXISTS idx_snap_run ON snapshots(run_id);
CREATE INDEX IF NOT EXISTS idx_games_creator ON games(creator_type, creator_id);

CREATE TABLE IF NOT EXISTS sort_appearances (
    run_id       INTEGER NOT NULL,
    collected_at TEXT NOT NULL,
    sort_id      TEXT NOT NULL,
    sort_name    TEXT,
    position     INTEGER NOT NULL,
    universe_id  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sort_run ON sort_appearances(run_id, sort_id);

CREATE TABLE IF NOT EXISTS passes (
    universe_id INTEGER NOT NULL,
    pass_id     INTEGER NOT NULL,
    name        TEXT,
    price       INTEGER,
    for_sale    INTEGER,
    created     TEXT,
    PRIMARY KEY (universe_id, pass_id)
);

CREATE TABLE IF NOT EXISTS badges (
    universe_id INTEGER NOT NULL,
    badge_id    INTEGER NOT NULL,
    name        TEXT,
    enabled     INTEGER,
    created     TEXT,
    awarded     INTEGER,
    awarded_day INTEGER,
    win_rate    REAL,
    PRIMARY KEY (universe_id, badge_id)
);

CREATE TABLE IF NOT EXISTS enrich (
    universe_id          INTEGER PRIMARY KEY,
    enriched_at          TEXT NOT NULL,
    n_passes             INTEGER,
    n_passes_for_sale    INTEGER,
    price_min            INTEGER,
    price_median         REAL,
    price_max            INTEGER,
    n_badges             INTEGER,
    badge_top_awarded    INTEGER,
    badge_top_awarded_day INTEGER,
    badge_2nd_ratio      REAL,
    badge_median_ratio   REAL,
    n_media              INTEGER,
    n_videos             INTEGER,
    n_social             INTEGER,
    has_discord          INTEGER,
    social_types         TEXT,
    icon_url             TEXT,
    errors               TEXT
);

CREATE TABLE IF NOT EXISTS creators (
    creator_type TEXT NOT NULL,
    creator_id   INTEGER NOT NULL,
    name         TEXT,
    verified     INTEGER,
    created      TEXT,
    member_count INTEGER,
    games_public INTEGER,
    expanded_at  TEXT,
    info_at      TEXT,
    PRIMARY KEY (creator_type, creator_id)
);

CREATE TABLE IF NOT EXISTS search_state (
    keyword    TEXT PRIMARY KEY,
    pages_done INTEGER DEFAULT 0,
    next_token TEXT,
    finished   INTEGER DEFAULT 0,
    found      INTEGER DEFAULT 0,
    last_run   TEXT
);

CREATE TABLE IF NOT EXISTS id_probes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    probed_at   TEXT NOT NULL,
    range_lo    INTEGER NOT NULL,
    range_hi    INTEGER NOT NULL,
    n_probed    INTEGER NOT NULL,
    n_found     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics (
    universe_id INTEGER PRIMARY KEY,
    computed_at TEXT,
    playing INTEGER, visits INTEGER, favorites INTEGER, up_votes INTEGER, down_votes INTEGER,
    like_ratio REAL, like_wilson REAL,
    fav_per_1k_visits REAL, votes_per_1k_visits REAL, ccu_per_1m_visits REAL,
    age_days REAL, days_since_update REAL, updates_seen INTEGER,
    visits_per_day REAL, visits_per_day_recent REAL, new_players_day INTEGER, returning_share REAL,
    playing_peak INTEGER, playing_avg REAL, n_snapshots INTEGER,
    n_passes INTEGER, price_median REAL, price_max INTEGER,
    n_badges INTEGER, badge_2nd_ratio REAL, badge_median_ratio REAL,
    n_media INTEGER, n_videos INTEGER, has_discord INTEGER, n_social INTEGER, desc_len INTEGER,
    creator_games INTEGER, creator_members INTEGER, creator_age_days REAL,
    in_random_sample INTEGER,
    quality_score REAL, retention_score REAL, monetization_score REAL,
    design_score REAL
);

CREATE TABLE IF NOT EXISTS design_reviews (
    universe_id          INTEGER PRIMARY KEY,
    reviewed_at          TEXT NOT NULL,
    reviewer             TEXT,
    art_direction        REAL,
    concept_clarity      REAL,
    hook                 REAL,
    retention_design     REAL,
    monetization_design  REAL,
    polish               REAL,
    design_score         REAL,
    target_age           TEXT,
    target_audience      TEXT,
    visual_style         TEXT,
    core_loop            TEXT,
    retention_hooks      TEXT,
    strengths            TEXT,
    weaknesses           TEXT,
    notes                TEXT
);
"""

# Colonnes ajoutées après coup à des tables existantes (migration douce)
MIGRATIONS = {
    "games": {"icon_url": "TEXT"},
    "runs": {"kind": "TEXT"},
    "id_probes": {"n_exist": "INTEGER"},  # IDs existants avant filtre « jeu visité au moins une fois »
    "metrics": {"design_score": "REAL"},
}

def connect(path: str | Path, check_same_thread: bool = True) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # plusieurs files écrivent en parallèle (et le tableau de bord lit) : attente généreuse sur le verrou
    conn = sqlite3.connect(str(path), check_same_thread=check_same_thread, timeout=120)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")  # sûr en mode WAL, écritures bien plus rapides
    conn.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, typ in cols.items():
            if col not in have:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                except sqlite3.OperationalError as e:  # ajoutée entre-temps par un autre processus
                    if "duplicate column" not in str(e):
                        raise
    conn.commit()
    return conn


def start_run(conn: sqlite3.Connection, ts: str, kind: str = "collect") -> int:
    cur = conn.execute("INSERT INTO runs(started_at, kind) VALUES (?, ?)", (ts, kind))
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, ts: str, n_games: int, n_sorts: int, errors: list[str]) -> None:
    conn.execute(
        "UPDATE runs SET finished_at=?, n_games=?, n_sorts=?, errors=? WHERE id=?",
        (ts, n_games, n_sorts, "\n".join(errors[:200]) or None, run_id),
    )
    conn.commit()


def add_source(conn: sqlite3.Connection, universe_id: int, source: str, detail: str | None, ts: str) -> None:
    conn.execute("INSERT OR IGNORE INTO game_sources(universe_id, source, detail, first_at) VALUES (?,?,?,?)",
                 (int(universe_id), source, detail, ts))


def upsert_game(conn: sqlite3.Connection, g: dict, ts: str) -> None:
    creator = g.get("creator") or {}
    conn.execute(
        """
        INSERT INTO games(universe_id, root_place_id, name, description, creator_id, creator_name,
                          creator_type, creator_verified, genre, genre_l1, genre_l2, max_players,
                          price, avatar_type, created, updated, first_seen, last_seen)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(universe_id) DO UPDATE SET
            root_place_id=excluded.root_place_id, name=excluded.name, description=excluded.description,
            creator_id=excluded.creator_id, creator_name=excluded.creator_name,
            creator_type=excluded.creator_type, creator_verified=excluded.creator_verified,
            genre=excluded.genre, genre_l1=excluded.genre_l1, genre_l2=excluded.genre_l2,
            max_players=excluded.max_players, price=excluded.price, avatar_type=excluded.avatar_type,
            created=excluded.created, updated=excluded.updated, last_seen=excluded.last_seen
        """,
        (
            int(g["id"]), g.get("rootPlaceId"), g.get("name"), g.get("description"),
            creator.get("id"), creator.get("name"), creator.get("type"),
            int(bool(creator.get("hasVerifiedBadge"))),
            g.get("genre"), g.get("genre_l1"), g.get("genre_l2"), g.get("maxPlayers"), g.get("price"),
            g.get("universeAvatarType"), g.get("created"), g.get("updated"), ts, ts,
        ),
    )
    if creator.get("id") and creator.get("type") in ("User", "Group"):
        conn.execute(
            "INSERT OR IGNORE INTO creators(creator_type, creator_id, name, verified) VALUES (?,?,?,?)",
            (creator.get("type"), int(creator["id"]), creator.get("name"), int(bool(creator.get("hasVerifiedBadge")))),
        )


def insert_snapshot(conn: sqlite3.Connection, run_id: int, g: dict, votes: dict | None, ts: str) -> None:
    up = (votes or {}).get("upVotes")
    down = (votes or {}).get("downVotes")
    ratio = None
    if up is not None and down is not None and (up + down) > 0:
        ratio = round(up / (up + down), 4)
    conn.execute(
        """INSERT INTO snapshots(run_id, universe_id, collected_at, playing, visits, favorites,
                                 up_votes, down_votes, like_ratio, updated)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (run_id, int(g["id"]), ts, g.get("playing"), g.get("visits"), g.get("favoritedCount"), up, down, ratio, g.get("updated")),
    )


def insert_sort_appearance(conn: sqlite3.Connection, run_id: int, ts: str, sort_id: str, sort_name: str, position: int, universe_id: int) -> None:
    conn.execute(
        "INSERT INTO sort_appearances(run_id, collected_at, sort_id, sort_name, position, universe_id) VALUES (?,?,?,?,?,?)",
        (run_id, ts, sort_id, sort_name, position, universe_id),
    )
