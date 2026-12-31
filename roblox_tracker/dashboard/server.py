"""Tableau de bord local : petit serveur HTTP (bibliothèque standard) + une page HTML."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path as _P

ROOT_TC = _P(__file__).resolve().parent.parent.parent
from pathlib import Path

from .. import db as dbmod
from .. import discovery, review

STATIC = Path(__file__).parent / "static"

GAME_COLS = """g.universe_id, g.root_place_id, g.name, g.creator_name, g.creator_type, g.creator_verified,
  COALESCE(NULLIF(g.genre_l1,''), NULLIF(g.genre,''), 'Inconnu') AS genre, g.genre_l2, g.max_players,
  g.created, g.updated, g.icon_url,
  m.playing, m.visits, m.favorites, m.like_ratio, m.like_wilson, m.fav_per_1k_visits, m.ccu_per_1m_visits,
  m.age_days, m.days_since_update, m.updates_seen, m.visits_per_day, m.visits_per_day_recent,
  m.new_players_day, m.returning_share, m.playing_peak, m.n_snapshots, m.n_passes, m.price_median, m.price_max,
  m.n_badges, m.badge_2nd_ratio, m.n_media, m.n_videos, m.has_discord, m.desc_len, m.creator_games,
  m.creator_members, m.in_random_sample, m.quality_score, m.retention_score, m.monetization_score,
  m.design_score, d.visual_style, d.target_audience, d.retention_hooks"""

# jointures communes : jeux + indicateurs + note de conception
FROM_GMD = "FROM games g JOIN metrics m USING(universe_id) LEFT JOIN design_reviews d USING(universe_id)"

SORTABLE = {"playing", "visits", "favorites", "like_ratio", "like_wilson", "fav_per_1k_visits", "ccu_per_1m_visits",
            "age_days", "days_since_update", "visits_per_day", "visits_per_day_recent", "returning_share",
            "n_passes", "price_median", "n_badges", "quality_score", "retention_score", "monetization_score", "name",
            "created", "updated", "playing_peak", "new_players_day", "design_score"}

NOT_REVIEWED = "non noté"
EXCLUDED_BUCKETS = {"inconnu", NOT_REVIEWED}

OBJECTIVES = {"playing", "playing_peak", "visits", "favorites", "visits_per_day", "visits_per_day_recent"}


def bucket(v, edges: list[tuple[float, str]], none="inconnu"):
    if v is None:
        return none
    for hi, label in edges:
        if v <= hi:
            return label
    return edges[-1][1]


DIMENSIONS = {
    "genre": ("Genre", lambda r: r["genre"]),
    "genre_l2": ("Sous-genre", lambda r: r["genre_l2"] or "aucun"),
    "passes": ("Nb de game passes", lambda r: bucket(r["n_passes"], [(0, "0"), (2, "1-2"), (5, "3-5"), (10, "6-10"), (math.inf, "11+")])),
    "price": ("Prix médian des passes", lambda r: bucket(r["price_median"], [(49, "<50 R$"), (199, "50-199 R$"), (499, "200-499 R$"), (math.inf, "500+ R$")], "aucun pass")),
    "max_players": ("Joueurs max / serveur", lambda r: bucket(r["max_players"], [(1, "1 (solo)"), (6, "2-6"), (12, "7-12"), (24, "13-24"), (50, "25-50"), (math.inf, "51+")])),
    "badges": ("Nb de badges", lambda r: bucket(r["n_badges"], [(0, "0"), (5, "1-5"), (20, "6-20"), (math.inf, "21+")])),
    "update": ("Dernière mise à jour", lambda r: bucket(r["days_since_update"], [(7, "< 7 j"), (30, "7-30 j"), (180, "1-6 mois"), (math.inf, "> 6 mois")])),
    "age": ("Âge du jeu", lambda r: bucket(r["age_days"], [(30, "< 1 mois"), (180, "1-6 mois"), (365, "6-12 mois"), (1095, "1-3 ans"), (math.inf, "> 3 ans")])),
    "creator_type": ("Type de créateur", lambda r: r["creator_type"] or "inconnu"),
    "verified": ("Créateur vérifié", lambda r: "oui" if r["creator_verified"] else "non"),
    "discord": ("Lien Discord", lambda r: "inconnu" if r["has_discord"] is None else ("oui" if r["has_discord"] else "non")),
    "media": ("Nb d'images / vidéos", lambda r: bucket(r["n_media"], [(1, "0-1"), (4, "2-4"), (9, "5-9"), (math.inf, "10+")])),
    "videos": ("Vidéo de présentation", lambda r: "inconnu" if r["n_videos"] is None else ("oui" if r["n_videos"] else "non")),
    "desc": ("Longueur description", lambda r: bucket(r["desc_len"], [(50, "< 50 car."), (300, "50-300"), (1000, "300-1000"), (math.inf, "1000+")])),
    "creator_games": ("Nb de jeux du créateur", lambda r: bucket(r["creator_games"], [(1, "1"), (5, "2-5"), (20, "6-20"), (math.inf, "21+")])),
    "group_members": ("Membres du groupe", lambda r: bucket(r["creator_members"], [(99, "< 100"), (9999, "100-10k"), (99999, "10k-100k"), (math.inf, "100k+")], "pas un groupe")),
    "design": ("Note de conception", lambda r: bucket(r["design_score"], [(34.9, "< 35"), (49.9, "35-49"), (64.9, "50-64"), (79.9, "65-79"), (math.inf, "80+")], NOT_REVIEWED)),
    "visual_style": ("Style visuel", lambda r: r["visual_style"] or NOT_REVIEWED),
    "audience": ("Public visé", lambda r: r["target_audience"] or NOT_REVIEWED),
}


def _hook_dim(key):
    return lambda r: NOT_REVIEWED if r["retention_hooks"] is None else ("oui" if key in r["retention_hooks"].split(",") else "non")


for _k, _label in review.HOOKS.items():
    DIMENSIONS[f"hook_{_k}"] = (f"Boucle : {_label.split(' (')[0]}", _hook_dim(_k))


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    s = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - s) / d, (c + s) / d)


class App:
    def __init__(self, db_path: str):
        self.db_path = db_path
        dbmod.connect(db_path).close()  # crée / migre le schéma
        self.local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._conns_lock = threading.Lock()

    def conn(self) -> sqlite3.Connection:
        if not hasattr(self.local, "c"):
            c = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            self.local.c = c
            with self._conns_lock:
                self._conns.append(c)
        return self.local.c

    def close(self) -> None:
        """Ferme toutes les connexions ouvertes (nécessaire sous Windows pour libérer le fichier)."""
        with self._conns_lock:
            for c in self._conns:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
            self._conns.clear()
        self.local = threading.local()

    def rows(self, sql, params=()):
        return [dict(r) for r in self.conn().execute(sql, params).fetchall()]

    # ----------------------------------------------------------- endpoints
    def status(self, q):
        c = self.conn()
        one = lambda s: c.execute(s).fetchone()[0]
        return {
            "games": one("SELECT COUNT(*) FROM games"),
            "with_metrics": one("SELECT COUNT(*) FROM metrics"),
            "enriched": one("SELECT COUNT(*) FROM enrich"),
            "snapshots": one("SELECT COUNT(*) FROM snapshots"),
            "creators": one("SELECT COUNT(*) FROM creators"),
            "creators_expanded": one("SELECT COUNT(*) FROM creators WHERE expanded_at IS NOT NULL"),
            "keywords": one("SELECT COUNT(*) FROM search_state"),
            "keywords_done": one("SELECT COUNT(*) FROM search_state WHERE finished=1"),
            "random_sample": one("SELECT COUNT(DISTINCT universe_id) FROM game_sources WHERE source='random'"),
            "passes": one("SELECT COUNT(*) FROM passes"),
            "badges": one("SELECT COUNT(*) FROM badges"),
            "first_seen": one("SELECT MIN(first_seen) FROM games"),
            "last_snapshot": one("SELECT MAX(collected_at) FROM snapshots"),
            "metrics_at": one("SELECT MAX(computed_at) FROM metrics"),
            "sources": self.rows("SELECT source, COUNT(DISTINCT universe_id) AS n FROM game_sources GROUP BY source ORDER BY n DESC"),
            "probes": self.rows("""SELECT CASE WHEN range_hi - range_lo < 1000 THEN 'neighbors' ELSE 'uniform' END AS mode,
                                   SUM(n_probed) AS probed, SUM(n_found) AS found FROM id_probes GROUP BY 1"""),
            "runs": self.rows("SELECT id, kind, started_at, finished_at, n_games, LENGTH(errors) - LENGTH(REPLACE(errors, char(10), '')) + (errors IS NOT NULL) AS n_errors FROM runs ORDER BY id DESC LIMIT 15"),
            "playing_dist": self.rows("""SELECT CASE WHEN playing IS NULL OR playing = 0 THEN '0'
                                         WHEN playing < 10 THEN '1-9' WHEN playing < 100 THEN '10-99'
                                         WHEN playing < 1000 THEN '100-999' WHEN playing < 10000 THEN '1k-10k'
                                         WHEN playing < 100000 THEN '10k-100k' ELSE '100k+' END AS b, COUNT(*) AS n
                                         FROM metrics GROUP BY 1"""),
        }

    def _filters(self, q):
        where, params = ["1=1"], []
        if q.get("q"):
            where.append("(g.name LIKE ? OR g.creator_name LIKE ?)")
            params += [f"%{q['q']}%"] * 2
        if q.get("genre"):
            where.append("COALESCE(NULLIF(g.genre_l1,''), NULLIF(g.genre,''), 'Inconnu') = ?")
            params.append(q["genre"])
        for key, col, op in (("min_playing", "m.playing", ">="), ("max_playing", "m.playing", "<="),
                             ("min_visits", "m.visits", ">="), ("max_age", "m.age_days", "<="),
                             ("min_quality", "m.quality_score", ">=")):
            if q.get(key) not in (None, ""):
                where.append(f"{col} {op} ?")
                params.append(float(q[key]))
        if q.get("sample") == "random":
            where.append("m.in_random_sample = 1")
        if q.get("reviewed") == "1":
            where.append("d.design_score IS NOT NULL")
        return " AND ".join(where), params

    def games(self, q):
        where, params = self._filters(q)
        sort = q.get("sort") if q.get("sort") in SORTABLE else "playing"
        order = "ASC" if q.get("order") == "asc" else "DESC"
        limit = min(int(q.get("limit", 50)), 500)
        offset = int(q.get("offset", 0))
        base = f"{FROM_GMD} WHERE {where}"
        total = self.conn().execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        sort_col = f"g.{sort}" if sort in ("name", "created", "updated") else f"m.{sort}"
        rows = self.rows(f"SELECT {GAME_COLS} {base} ORDER BY {sort_col} IS NULL, {sort_col} {order} LIMIT ? OFFSET ?",
                         params + [limit, offset])
        return {"total": total, "rows": rows}

    def game(self, uid: int):
        g = self.rows(f"SELECT {GAME_COLS}, g.description FROM games g LEFT JOIN metrics m USING(universe_id) "
                      f"LEFT JOIN design_reviews d USING(universe_id) WHERE g.universe_id=?", (uid,))
        if not g:
            return {"error": "introuvable"}
        rev = self.rows("SELECT * FROM design_reviews WHERE universe_id=?", (uid,))
        return {
            "game": g[0],
            "review": rev[0] if rev else None,
            "criteria": review.CRITERIA_LABELS, "weights": review.WEIGHTS, "hooks": review.HOOKS,
            "history": self.rows("SELECT collected_at, playing, visits, favorites, like_ratio FROM snapshots WHERE universe_id=? ORDER BY id", (uid,)),
            "passes": self.rows("SELECT name, price, for_sale FROM passes WHERE universe_id=? ORDER BY price IS NULL, price", (uid,)),
            "badges": self.rows("SELECT name, awarded, awarded_day, win_rate, created FROM badges WHERE universe_id=? ORDER BY awarded DESC", (uid,)),
            "sources": self.rows("SELECT source, detail, first_at FROM game_sources WHERE universe_id=?", (uid,)),
            "sorts": self.rows("SELECT sort_name, MIN(position) AS best, COUNT(*) AS n FROM sort_appearances WHERE universe_id=? GROUP BY sort_name ORDER BY best", (uid,)),
        }

    def _all(self, q):
        where, params = self._filters(q)
        return self.rows(f"SELECT {GAME_COLS} {FROM_GMD} WHERE {where}", params)

    def genres(self, q):
        rows = self._all(q)
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(r["genre"], []).append(r)
        out = []
        for gname, lst in groups.items():
            playing = [r["playing"] or 0 for r in lst]
            recent = [r for r in lst if r["age_days"] is not None and r["age_days"] <= 180]
            def avg(k, L=lst):
                xs = [r[k] for r in L if r[k] is not None]
                return round(sum(xs) / len(xs), 3) if xs else None
            out.append({
                "genre": gname, "n": len(lst), "playing_total": sum(playing),
                "playing_median": statistics.median(playing), "playing_mean": round(sum(playing) / len(lst), 1),
                "share_100": round(sum(1 for p in playing if p >= 100) / len(lst), 4),
                "share_1000": round(sum(1 for p in playing if p >= 1000) / len(lst), 4),
                "recent_6m": len(recent),
                "recent_share_100": round(sum(1 for r in recent if (r["playing"] or 0) >= 100) / len(recent), 4) if recent else None,
                "like_ratio": avg("like_ratio"), "quality": avg("quality_score"), "retention": avg("retention_score"),
                "passes": avg("n_passes"), "price_median": avg("price_median"),
                "design": avg("design_score"), "n_reviewed": sum(1 for r in lst if r["design_score"] is not None),
            })
        out.sort(key=lambda x: -x["playing_total"])
        return {"rows": out}

    def proba(self, q):
        metric = q.get("metric") if q.get("metric") in OBJECTIVES else "playing"
        thr = float(q.get("threshold", 100))
        dim = q.get("dim", "genre")
        min_n = int(q.get("min_n", 10))
        rows = self._all(q)
        rows = [r for r in rows if r[metric] is not None]
        n_all = len(rows)
        k_all = sum(1 for r in rows if r[metric] >= thr)
        base = k_all / n_all if n_all else None

        def table(dkey):
            label, fn = DIMENSIONS[dkey]
            groups: dict[str, list[int]] = {}
            for r in rows:
                b = fn(r)
                g = groups.setdefault(b, [0, 0])
                g[0] += 1
                g[1] += r[metric] >= thr
            res = []
            for b, (n, k) in groups.items():
                lo, hi = wilson(k, n)
                res.append({"bucket": b, "n": n, "k": k, "rate": k / n if n else None, "lo": lo, "hi": hi,
                            "lift": (k / n) / base if base else None, "enough": n >= min_n})
            res.sort(key=lambda x: (not x["enough"], -(x["rate"] or 0)))
            return {"dim": dkey, "label": label, "rows": res}

        detail = table(dim) if dim in DIMENSIONS else None
        factors = []
        for dkey in DIMENSIONS:
            for r in table(dkey)["rows"]:
                if r["enough"] and r["bucket"] not in EXCLUDED_BUCKETS:
                    factors.append({"dim": DIMENSIONS[dkey][0], **r})
        factors.sort(key=lambda x: -(x["lift"] or 0))
        return {"metric": metric, "threshold": thr, "n": n_all, "k": k_all, "base": base,
                "detail": detail, "top_factors": factors[:15], "worst_factors": factors[-10:][::-1],
                "dimensions": {k: v[0] for k, v in DIMENSIONS.items()}}

    # ------------------------------------------------------------ plan de jeu
    def _by_ids(self, sql: str, ids: list[int]) -> list[dict]:
        out = []
        for i in range(0, len(ids), 900):
            chunk = ids[i:i + 900]
            out += self.rows(sql.replace("{ids}", ",".join("?" * len(chunk))), chunk)
        return out

    def plan(self, q):
        """Recette d'un genre : ce qui distingue les jeux qui atteignent l'objectif de ceux qui échouent."""
        metric = q.get("metric") if q.get("metric") in OBJECTIVES else "playing"
        thr = float(q.get("threshold", 100))
        qq = {**q, "min_visits": q.get("min_visits") or "1"}
        rows = [r for r in self._all(qq) if r[metric] is not None]
        win = [r for r in rows if r[metric] >= thr]
        lose = [r for r in rows if r[metric] < thr]
        ids_w = {r["universe_id"] for r in win}

        def med(lst, k):
            xs = [r[k] for r in lst if r[k] is not None]
            return (round(statistics.median(xs), 2) if xs else None), len(xs)

        numeric = [("max_players", "Joueurs max / serveur"), ("n_passes", "Nb de game passes"),
                   ("price_median", "Prix médian des passes (R$)"), ("price_max", "Prix du pass le plus cher (R$)"),
                   ("n_badges", "Nb de badges"), ("badge_2nd_ratio", "Part qui obtient le 2e badge"),
                   ("days_since_update", "Jours depuis la dernière MAJ"), ("updates_seen", "MAJ vues pendant le suivi"),
                   ("n_media", "Nb d'images / vidéos"), ("n_videos", "Nb de vidéos"), ("desc_len", "Longueur description"),
                   ("age_days", "Âge du jeu (jours)"), ("creator_games", "Jeux publics du créateur"),
                   ("design_score", "Note de conception")]
        extra = {r["universe_id"]: r for r in self._by_ids(
            "SELECT universe_id, price_max, updates_seen FROM metrics WHERE universe_id IN ({ids})",
            [r["universe_id"] for r in rows])}
        for r in rows:
            r.update({k: extra.get(r["universe_id"], {}).get(k) for k in ("price_max", "updates_seen")})
        num = []
        for k, label in numeric:
            mw, nw = med(win, k)
            ml, nl = med(lose, k)
            num.append({"key": k, "label": label, "win": mw, "lose": ml, "n_win": nw, "n_lose": nl})

        def share(lst, fn):
            c: dict[str, int] = {}
            for r in lst:
                b = fn(r)
                if b is None:
                    continue
                for v in (b if isinstance(b, list) else [b]):
                    c[v] = c.get(v, 0) + 1
            return c, len(lst)

        def compare(fn, label, only=None, top=12):
            cw, nw = share(win if only is None else [r for r in win if only(r)], fn)
            cl, nl = share(lose if only is None else [r for r in lose if only(r)], fn)
            keys = sorted(set(cw) | set(cl), key=lambda k: -(cw.get(k, 0) / nw if nw else 0))
            out = [{"value": k, "win": cw.get(k, 0) / nw if nw else None, "lose": cl.get(k, 0) / nl if nl else None,
                    "k_win": cw.get(k, 0), "k_lose": cl.get(k, 0)} for k in keys[:top]]
            return {"label": label, "n_win": nw, "n_lose": nl, "rows": out}

        reviewed = lambda r: r["design_score"] is not None
        cats = [
            compare(DIMENSIONS["max_players"][1], "Joueurs max / serveur"),
            compare(DIMENSIONS["passes"][1], "Nb de game passes", only=lambda r: r["n_passes"] is not None),
            compare(DIMENSIONS["update"][1], "Fraîcheur de la MAJ"),
            compare(DIMENSIONS["videos"][1], "Vidéo de présentation", only=lambda r: r["n_videos"] is not None),
            compare(DIMENSIONS["age"][1], "Âge du jeu"),
            compare(lambda r: r["creator_type"] or "inconnu", "Type de créateur"),
            compare(lambda r: r["visual_style"], "Style visuel (jeux notés)", only=reviewed),
            compare(lambda r: r["target_audience"], "Public visé (jeux notés)", only=reviewed),
            compare(lambda r: [review.HOOKS[h].split(" (")[0] for h in (r["retention_hooks"] or "").split(",") if h in review.HOOKS],
                    "Boucles de rétention (jeux notés)", only=reviewed),
        ]

        # mots des titres (présence par jeu)
        def words(r):
            ws = {w for w in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", (r["name"] or "").lower()) if w not in discovery.STOPWORDS}
            return list(ws)
        title_words = compare(words, "Mots fréquents dans les titres", top=15)

        # game passes : fourchettes de prix et noms fréquents
        passes = self._by_ids("SELECT universe_id, name, price FROM passes WHERE universe_id IN ({ids})",
                              [r["universe_id"] for r in rows if r["n_passes"]])
        price_b = [(49, "< 50 R$"), (99, "50-99"), (199, "100-199"), (499, "200-499"), (999, "500-999"), (math.inf, "1 000+")]
        pb = {"win": {}, "lose": {}}
        names = {"win": {}, "lose": {}}
        seen_name: set[tuple[int, str]] = set()
        for p in passes:
            side = "win" if p["universe_id"] in ids_w else "lose"
            if p["price"]:
                b = bucket(p["price"], price_b)
                pb[side][b] = pb[side].get(b, 0) + 1
            nm = re.sub(r"[^a-z0-9+ ]", "", (p["name"] or "").lower()).strip()
            nm = re.sub(r"\s+", " ", nm)
            if nm and (p["universe_id"], nm) not in seen_name:
                seen_name.add((p["universe_id"], nm))
                names[side][nm] = names[side].get(nm, 0) + 1
        tot = {s: sum(pb[s].values()) for s in pb}
        price_ranges = [{"value": lab, "win": pb["win"].get(lab, 0) / tot["win"] if tot["win"] else None,
                         "lose": pb["lose"].get(lab, 0) / tot["lose"] if tot["lose"] else None} for _, lab in price_b]
        n_pw = sum(1 for r in win if r["n_passes"] is not None)
        n_pl = sum(1 for r in lose if r["n_passes"] is not None)
        top_names = sorted(names["win"], key=lambda k: -names["win"][k])[:12]
        pass_names = [{"value": k, "win": names["win"][k] / n_pw if n_pw else None,
                       "lose": names["lose"].get(k, 0) / n_pl if n_pl else None} for k in top_names]

        # entonnoir des badges : part du badge le plus obtenu pour les rangs 2..8 (médiane)
        badges = self._by_ids("SELECT universe_id, awarded FROM badges WHERE universe_id IN ({ids}) AND awarded IS NOT NULL",
                              [r["universe_id"] for r in rows if r["n_badges"]])
        per: dict[int, list[int]] = {}
        for b in badges:
            per.setdefault(b["universe_id"], []).append(b["awarded"])
        funnel = {"win": [[] for _ in range(8)], "lose": [[] for _ in range(8)]}
        for uid, aw in per.items():
            aw.sort(reverse=True)
            if not aw or not aw[0]:
                continue
            side = "win" if uid in ids_w else "lose"
            for i in range(min(8, len(aw))):
                funnel[side][i].append(aw[i] / aw[0])
        badge_funnel = [{"rank": i + 1,
                         "win": round(statistics.median(funnel["win"][i]), 4) if funnel["win"][i] else None,
                         "lose": round(statistics.median(funnel["lose"][i]), 4) if funnel["lose"][i] else None,
                         "n_win": len(funnel["win"][i]), "n_lose": len(funnel["lose"][i])} for i in range(8)]

        # jeux modèles : meilleur ratio succès / récence
        models = sorted(win, key=lambda r: -(r[metric] / max(r["age_days"] or 3650, 14)))[:10]
        models = [{k: r[k] for k in ("universe_id", "name", "icon_url", "creator_name", "age_days", "playing", "visits",
                                     "design_score", "max_players", "n_passes", "visual_style")} | {"value": r[metric]}
                  for r in models]
        warn = []
        if len(win) < 20:
            warn.append(f"Seulement {len(win)} jeux atteignent l'objectif : la recette est indicative. Baisse le seuil ou élargis le genre.")
        if len(lose) < 20:
            warn.append(f"Seulement {len(lose)} jeux échouent : comparaison peu fiable.")
        n_rev_w = sum(1 for r in win if reviewed(r))
        if n_rev_w < 20:
            warn.append(f"{n_rev_w} gagnants seulement ont une note de conception : style, public et boucles sont encore peu représentatifs.")
        return {"metric": metric, "threshold": thr, "genre": q.get("genre") or "Tous", "n_win": len(win), "n_lose": len(lose),
                "base": len(win) / len(rows) if rows else None, "warnings": warn, "numeric": num, "categories": cats,
                "title_words": title_words, "price_ranges": price_ranges, "pass_names": pass_names,
                "pass_games": {"win": n_pw, "lose": n_pl}, "badge_funnel": badge_funnel, "models": models}

    def genre_list(self, q):
        return self.rows("""SELECT COALESCE(NULLIF(genre_l1,''), NULLIF(genre,''), 'Inconnu') AS genre, COUNT(*) AS n
                            FROM games GROUP BY 1 ORDER BY n DESC""")


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                routes = {"/api/status": app.status, "/api/games": app.games, "/api/genres": app.genres,
                          "/api/proba": app.proba, "/api/genre_list": app.genre_list, "/api/plan": app.plan}
                if u.path in routes:
                    data = routes[u.path](q)
                elif u.path == "/api/themes":
                    tj = ROOT_TC / "exports" / "themes.json"
                    data = sorted(json.loads(tj.read_text(encoding="utf-8"))["themes"]) if tj.exists() else []
                elif u.path == "/api/topo":
                    from .. import topo
                    page, md = topo.construire(app.conn(), q.get("objectif", ""), q.get("theme") or None)
                    data = {"page": "/topos/" + page.name, "md": str(md)}
                elif u.path.startswith("/topos/"):
                    f = ROOT_TC / "exports" / "topos" / urllib.parse.unquote(u.path.split("/", 2)[2])
                    if f.parent.name != "topos" or not f.exists():
                        return self._send(404, b"not found", "text/plain")
                    return self._send(200, f.read_bytes(), "text/html; charset=utf-8")
                elif u.path.startswith(("/machine/", "/data/captures/")):
                    if u.path.startswith("/machine/"):
                        base, reste = (ROOT_TC / "machine").resolve(), u.path.split("/", 2)[2]
                    else:
                        base, reste = (ROOT_TC / "data" / "captures").resolve(), u.path.split("/", 3)[3]
                    f = (base / urllib.parse.unquote(reste)).resolve()
                    if base not in f.parents or not f.is_file():
                        return self._send(404, b"not found", "text/plain")
                    ct = {".png": "image/png", ".jpg": "image/jpeg", ".md": "text/plain; charset=utf-8",
                          ".json": "application/json"}.get(f.suffix.lower(), "application/octet-stream")
                    return self._send(200, f.read_bytes(), ct)
                elif u.path.startswith("/api/game/"):
                    data = app.game(int(u.path.rsplit("/", 1)[1]))
                else:
                    return self._send(404, b"not found", "text/plain")
                self._send(200, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")
            except Exception as e:  # erreur visible dans la page plutôt qu'un plantage
                self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")

    return H


def serve(db_path: str, port: int = 8765, open_browser: bool = True) -> None:
    app = App(db_path)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = f"http://127.0.0.1:{port}/"
    print(f"Tableau de bord : {url}  (Ctrl+C pour arrêter)")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
