"""Découverte massive de jeux : recherche par mots-clés, créateurs, échantillon aléatoire d'IDs."""
from __future__ import annotations

import logging
import random
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from . import db
from .api import BATCH_SIZE, RobloxAPIError, RobloxClient
from .collector import ingest_ids, now_iso, unknown_ids

log = logging.getLogger("roblox_tracker")

STOPWORDS = set("""the a an of and or to in on for with my your new update free best roblox game games
de la le les des du un une et en pour avec mon ma sur
2 3 x v1 v2 beta alpha test place s""".split())


# --------------------------------------------------------------- Recherche
def load_keywords(path: Path) -> list[str]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line.lower())
    return out


def auto_keywords(conn: sqlite3.Connection, n: int = 100) -> list[str]:
    """Mots fréquents dans les noms de jeux connus, pas encore épuisés (effet boule de neige).

    Seuls les mots FINIS sont écartés : un mot commencé mais pas fini revient pour être repris
    (avant, tout mot déjà dans search_state était exclu et la découverte s'arrêtait)."""
    searched = {r[0] for r in conn.execute("SELECT keyword FROM search_state WHERE finished=1")}
    c: Counter[str] = Counter()
    for (name,) in conn.execute("SELECT name FROM games WHERE name IS NOT NULL"):
        for w in re.findall(r"[a-zA-Z]{3,}", name.lower()):
            if w not in STOPWORDS:
                c[w] += 1
    return [w for w, _ in c.most_common(n * 20) if w not in searched][:n]


def search_crawl(conn: sqlite3.Connection, client: RobloxClient, keywords: list[str], max_pages: int,
                 run_id: int, errors: list[str], deadline: float) -> int:
    """Parcourt les mots-clés (reprend là où il s'était arrêté). Renvoie le nb de nouveaux jeux."""
    added = 0
    for kw in keywords:
        conn.execute("INSERT OR IGNORE INTO search_state(keyword) VALUES (?)", (kw,))
    conn.commit()
    placeholders = ",".join("?" * len(keywords)) or "''"
    todo = conn.execute(
        f"SELECT keyword, pages_done, next_token FROM search_state WHERE finished=0 AND keyword IN ({placeholders})",
        keywords).fetchall()
    for row in todo:
        if time.monotonic() > deadline:
            break
        kw, pages, token = row["keyword"], row["pages_done"], row["next_token"]
        found_ids: set[int] = set()
        finished = 0
        while pages < max_pages:
            try:
                games, token = client.search_page(kw, token)
            except RobloxAPIError as e:
                errors.append(f"recherche '{kw}' : {e}")
                break
            pages += 1
            found_ids.update(int(g["universeId"]) for g in games)
            if not token or not games:
                finished = 1
                break
        if pages >= max_pages:
            finished = 1
        new = unknown_ids(conn, found_ids)
        if found_ids:
            added += len(ingest_ids(conn, client, new, run_id, errors, source="search", detail=kw, workers=2))
            for uid in found_ids - new:
                db.add_source(conn, uid, "search", kw, now_iso())
        conn.execute("UPDATE search_state SET pages_done=?, next_token=?, finished=?, found=found+?, last_run=? WHERE keyword=?",
                     (pages, token, finished, len(found_ids), now_iso(), kw))
        conn.commit()
        log.info("recherche '%s' : %d jeux (%d nouveaux)", kw, len(found_ids), len(new))
    return added  # compté par l'étape elle-même (les autres étapes ajoutent des jeux en parallèle)


# --------------------------------------------------------------- Créateurs
def creator_crawl(conn: sqlite3.Connection, client: RobloxClient, run_id: int, errors: list[str],
                  deadline: float, max_creators: int = 500, creator_type: str | None = None,
                  until_deadline: bool = False) -> int:
    """Récupère les autres jeux publics des créateurs connus (priorité aux créateurs de jeux populaires).

    creator_type : "User" ou "Group" seulement (endpoints aux limites très différentes : 200/min contre 30/min,
    d'où deux files séparées en parallèle). until_deadline : enchaîne les paquets de max_creators jusqu'à l'échéance."""
    added = 0
    pending: set[int] = set()
    skipped: set[tuple[str, int]] = set()
    while time.monotonic() < deadline:
        where = "c.expanded_at IS NULL" + (" AND c.creator_type=?" if creator_type else "")
        params = ([creator_type] if creator_type else []) + [max_creators]
        todo = conn.execute(
            # sous-requête corrélée (index universe_id, collected_at) : ~1000x plus rapide que la jointure
            # sur un GROUP BY de tous les relevés (40 s+ par appel sur une base de 50 000 jeux)
            f"""SELECT c.creator_type, c.creator_id,
                      MAX(COALESCE((SELECT s.playing FROM snapshots s WHERE s.universe_id=g.universe_id
                                    ORDER BY s.collected_at DESC LIMIT 1), 0)) AS best
               FROM creators c JOIN games g ON g.creator_type=c.creator_type AND g.creator_id=c.creator_id
               WHERE {where}
               GROUP BY c.creator_type, c.creator_id ORDER BY best DESC LIMIT ?""", params[:-1] + [max_creators + len(skipped)]).fetchall()
        todo = [r for r in todo if (r["creator_type"], r["creator_id"]) not in skipped]
        if not todo:
            break
        for row in todo:
            if time.monotonic() > deadline:
                break
            ctype, cid = row["creator_type"], row["creator_id"]
            try:
                games = client.creator_games(ctype, cid)
            except RobloxAPIError as e:
                errors.append(f"créateur {ctype} {cid} : {e}")
                if e.status in (None, 429) or (e.status or 0) >= 500:
                    skipped.add((ctype, cid))  # échec temporaire : on réessaiera au prochain cycle
                    continue
                games = []
            ids = {int(g["id"]) for g in games if g.get("id")}
            conn.execute("UPDATE creators SET expanded_at=?, games_public=? WHERE creator_type=? AND creator_id=?",
                         (now_iso(), len(ids), ctype, cid))
            conn.commit()  # ne jamais garder la base verrouillée pendant une requête réseau
            pending |= unknown_ids(conn, ids)
            if len(pending) >= BATCH_SIZE * 4:
                added += len(ingest_ids(conn, client, unknown_ids(conn, pending), run_id, errors, source="creator"))
                pending.clear()
        if not until_deadline:
            break
    if pending:
        added += len(ingest_ids(conn, client, unknown_ids(conn, pending), run_id, errors, source="creator"))
    return added


def creator_info(conn: sqlite3.Connection, client: RobloxClient, errors: list[str], deadline: float,
                 limit: int = 300, creator_type: str | None = None) -> int:
    """Ancienneté des comptes et nb de membres des groupes."""
    where = "info_at IS NULL" + (" AND creator_type=?" if creator_type else "")
    rows = conn.execute(f"SELECT creator_type, creator_id FROM creators WHERE {where} LIMIT ?",
                        ([creator_type] if creator_type else []) + [limit]).fetchall()
    n = 0
    for r in rows:
        if time.monotonic() > deadline:
            break
        try:
            if r["creator_type"] == "Group":
                d = client.group_info(r["creator_id"])
                conn.execute("UPDATE creators SET member_count=?, info_at=? WHERE creator_type='Group' AND creator_id=?",
                             (d.get("memberCount"), now_iso(), r["creator_id"]))
            else:
                d = client.user_info(r["creator_id"])
                conn.execute("UPDATE creators SET created=?, info_at=? WHERE creator_type='User' AND creator_id=?",
                             (d.get("created"), now_iso(), r["creator_id"]))
            n += 1
        except RobloxAPIError as e:
            errors.append(f"info créateur {r['creator_id']} : {e}")
            conn.execute("UPDATE creators SET info_at=? WHERE creator_type=? AND creator_id=?",
                         (now_iso(), r["creator_type"], r["creator_id"]))
        conn.commit()  # chaque requête peut attendre plusieurs secondes : ne pas garder le verrou d'écriture
    return n


# ------------------------------------------------------- Échantillon aléatoire
def random_probe(conn: sqlite3.Connection, client: RobloxClient, run_id: int, errors: list[str],
                 deadline: float, batches: int = 40, mode: str = "neighbors",
                 lo: int | None = None, hi: int | None = None) -> dict:
    """Échantillon aléatoire de jeux, non biaisé par le succès (indispensable pour les probabilités).

    - mode "uniform"   : 50 universeIds tirés au hasard dans [lo, hi]. Le plus pur, mais rentable
                         seulement si les IDs sont denses.
    - mode "neighbors" : on prend un jeu connu au hasard et on teste un bloc de 50 IDs consécutifs
                         un peu plus loin. Les voisins d'ID sont des jeux créés au même moment, sans
                         lien avec leur succès : l'échantillon reste représentatif, avec bien plus de résultats.
    Chaque lot est journalisé dans id_probes (taux de réussite par mode).
    """
    if hi is None:
        hi = conn.execute("SELECT MAX(universe_id) FROM games").fetchone()[0] or 9_000_000_000
    lo = lo or 1
    seeds = [r[0] for r in conn.execute("SELECT universe_id FROM games ORDER BY RANDOM() LIMIT ?", (batches,))]
    probed = found_total = exist_total = 0
    for i in range(batches):
        if time.monotonic() > deadline:
            break
        if mode == "neighbors" and seeds:
            start = seeds[i % len(seeds)] + random.randint(1, 5000)
            ids = list(range(start, start + BATCH_SIZE))
            rlo, rhi = start, start + BATCH_SIZE - 1
        else:
            ids = random.sample(range(lo, hi + 1), BATCH_SIZE)
            rlo, rhi = lo, hi
        st: dict = {}
        n_err = len(errors)
        found = ingest_ids(conn, client, ids, run_id, errors, source="random", detail=mode,
                           keep=is_real_game, stats=st, lane="random")
        if any(e.startswith("games") for e in errors[n_err:]):
            continue  # lot non récupéré (429...) : ne pas le compter comme « 0 jeu trouvé »
        conn.execute("INSERT INTO id_probes(probed_at, range_lo, range_hi, n_probed, n_found, n_exist) VALUES (?,?,?,?,?,?)",
                     (now_iso(), rlo, rhi, len(ids), len(found), st.get("exist", 0)))
        conn.commit()
        probed += len(ids)
        found_total += len(found)
        exist_total += st.get("exist", 0)
    return {"probed": probed, "found": found_total, "exist": exist_total, "mode": mode}


def is_real_game(g: dict) -> bool:
    """Les universeIds sont quasi tous attribués, surtout à des places par défaut (« X's Place »)
    créées à l'inscription et jamais visitées. On ne garde que les jeux visités au moins une fois :
    la population étudiée = jeux réellement lancés."""
    return (g.get("visits") or 0) > 0
