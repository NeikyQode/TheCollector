"""Tests hors ligne (aucun appel réseau) : python -m unittest discover tests"""
import json
import tempfile
import time
import unittest
from pathlib import Path

from roblox_tracker import analysis, db, discovery, enrich, metrics, review
from roblox_tracker.collector import collect, snapshot_all
from roblox_tracker.crawl import crawl_cycle
from roblox_tracker.dashboard.server import App

GENRES = ["Simulation", "Obby & Platformer", "Horror", "Roleplay & Avatar Sim", "Shooter"]


def fake_game(u, po=0, vo=0):
    playing = 0 if u % 4 == 0 else (u * 37) % 5000
    return {"id": u, "rootPlaceId": u * 10, "name": f"Jeu {u} {'simulator' if u % 2 else 'obby'}",
            "description": "x" * (u % 400), "genre": "All", "genre_l1": GENRES[u % len(GENRES)], "genre_l2": "",
            "creator": {"id": u % 40 + 1, "name": f"Créa {u % 40}", "type": "Group" if u % 2 else "User",
                        "hasVerifiedBadge": u % 10 == 0},
            "playing": playing + po * u, "visits": 1000 * u + vo * u, "favoritedCount": 5 * u,
            "maxPlayers": [1, 6, 12, 30][u % 4], "created": "2026-%02d-01T00:00:00Z" % (1 + u % 10),
            "updated": "2026-11-01T00:00:00Z"}


class FakeClient:
    MAX_ID = 3000

    def __init__(self, po=0, vo=0):
        self.po, self.vo = po, vo
        self.requests_done = 0
        self.session_id = "x"

    def exists(self, u):
        return 1 <= u <= self.MAX_ID and u % 3 != 0

    def get_sorts(self, max_pages=3):
        return [{"sortId": "top-trending", "sortDisplayName": "Tendances", "contentType": "Games",
                 "games": [{"universeId": 1}, {"universeId": 2}]},
                {"sortId": "filters", "contentType": "Filters"}]

    def get_sort_content(self, sort_id, **k):
        return [{"universeId": u} for u in (1, 2, 4, 5)]

    def search_page(self, q, token=None):
        page = int(token or 0)
        base = (sum(map(ord, q)) * 7 + page * 20) % 2500 + 1
        games = [{"universeId": u} for u in range(base, base + 20) if self.exists(u)]
        return games, (str(page + 1) if page < 2 else None)

    def creator_games(self, ctype, cid, max_pages=20):
        return [{"id": u} for u in range(cid, 600, 40) if self.exists(u)]

    def user_info(self, uid):
        return {"created": "2019-01-01T00:00:00Z"}

    def group_info(self, gid):
        return {"memberCount": gid * 100}

    def get_games(self, ids, errors=None, lane=None):
        return [fake_game(u, self.po, self.vo) for u in sorted(set(ids)) if self.exists(u)]

    def get_votes(self, ids, errors=None, lane=None):
        return {u: {"id": u, "upVotes": 90 * u, "downVotes": 10 * u + u % 7} for u in ids}

    def get_icons(self, ids, errors=None, lane=None):
        return {u: f"https://tr.rbxcdn.com/{u}.png" for u in ids}

    def place_to_universe(self, pid):
        return pid // 10

    def game_passes(self, u):
        return [{"id": u * 100 + i, "name": f"Pass {i}", "price": 25 * (i + 1), "for_sale": True, "created": None}
                for i in range(u % 6)]

    def badges(self, u):
        top = 100 * u
        return [{"id": u * 1000 + i, "name": f"Badge {i}", "enabled": True, "created": None,
                 "awarded": top // (i + 1), "awarded_day": max(u // (i + 1), 1), "win_rate": None} for i in range(u % 5)]

    def media(self, u):
        return [{"assetType": "Image"}] * (u % 7) + ([{"assetType": "YouTubeVideo"}] if u % 5 == 0 else [])

    def social_links(self, u):
        return [{"type": "Discord", "url": "x"}] if u % 3 == 1 else []

    def game_thumbnails(self, ids, count=4, size="768x432", errors=None):
        return {u: [f"https://tr.rbxcdn.com/{u}_{i}.png" for i in range(u % 3 + 1)] for u in ids}

    def download(self, url):
        return b"\x89PNG fake"


class OfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_collect_trends(self):
        r1 = collect(self.conn, FakeClient())
        self.assertEqual(r1["games"], 2)
        r2 = collect(self.conn, FakeClient(po=100, vo=500))
        self.conn.execute("UPDATE snapshots SET collected_at='2026-11-08T10:00:00+00:00' WHERE run_id=?", (r1["run_id"],))
        self.conn.execute("UPDATE snapshots SET collected_at='2026-11-08T11:00:00+00:00' WHERE run_id=?", (r2["run_id"],))
        tr = analysis.trends(self.conn, hours=24, limit=5)
        self.assertEqual(tr[0]["universe_id"], 2)
        self.assertEqual(tr[0]["visits_per_hour"], 1000)
        self.assertTrue(all(f.exists() for f in analysis.export_csv(self.conn, Path(self.tmp.name) / "exp")))

    def test_crawl_cycle_metrics_dashboard(self):
        client = FakeClient()
        kws = ["tycoon", "horror", "obby"]
        res = crawl_cycle(self.conn, client, kws, cycle_minutes=5, search_pages=3, random_batches=60, enrich_per_cycle=300)
        self.assertGreater(res["total"], 100)
        srcs = {r[0] for r in self.conn.execute("SELECT DISTINCT source FROM game_sources")}
        self.assertTrue({"explore", "search", "creator", "random"} <= srcs, srcs)
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM passes").fetchone()[0], 0)
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM badges").fetchone()[0], 0)
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM creators WHERE info_at IS NOT NULL").fetchone()[0], 0)
        # 2e relevé 4 h plus tard -> visites/jour récentes et part de retours
        r = snapshot_all(self.conn, FakeClient(vo=50))
        self.conn.execute("UPDATE snapshots SET collected_at=strftime('%Y-%m-%dT%H:%M:%S+00:00','now','-4 hours') WHERE run_id<?", (r["run_id"],))
        n = metrics.compute(self.conn)
        self.assertEqual(n, res["total"])
        m = self.conn.execute("SELECT * FROM metrics WHERE returning_share IS NOT NULL LIMIT 1").fetchone()
        self.assertIsNotNone(m)
        self.assertIsNotNone(self.conn.execute("SELECT MAX(quality_score) FROM metrics").fetchone()[0])

        app = App(str(self.path))
        st = app.status({})
        self.assertEqual(st["games"], res["total"])
        gl = app.games({"sort": "quality_score", "limit": "10"})
        self.assertEqual(len(gl["rows"]), 10)
        detail = app.game(gl["rows"][0]["universe_id"])
        self.assertIn("history", detail)
        self.assertTrue(app.genres({})["rows"])
        pr = app.proba({"metric": "playing", "threshold": "1000", "dim": "passes", "min_n": "5"})
        self.assertGreater(pr["n"], 0)
        self.assertTrue(pr["detail"]["rows"])
        self.assertTrue(pr["top_factors"])
        pr2 = app.proba({"metric": "playing", "threshold": "100", "sample": "random"})
        self.assertGreater(pr2["n"], 0)
        app.close()

    def test_enrich_summary(self):
        res = {"uid": 7, "errors": [], "passes": FakeClient().game_passes(5), "badges": FakeClient().badges(4),
               "media": [], "social": [{"type": "Discord"}]}
        s = enrich.summarize(res)
        self.assertEqual(s["n_passes"], 5)
        self.assertEqual(s["badge_2nd_ratio"], 0.5)
        self.assertEqual(s["has_discord"], 1)

    def test_design_review_and_plan(self):
        crawl_cycle(self.conn, FakeClient(), ["tycoon", "horror"], cycle_minutes=5, search_pages=3,
                    random_batches=3, enrich_per_cycle=200)
        metrics.compute(self.conn)
        root = Path(self.tmp.name) / "reviews"
        lot = review.export_batch(self.conn, FakeClient(), 12, root, seed=3, log=lambda *a: None)
        self.assertTrue((root / "GRILLE.md").exists())
        dirs = [d for d in lot.iterdir() if d.is_dir()]
        self.assertEqual(len(dirs), 12)
        fiche = json.loads((dirs[0] / "fiche.json").read_text(encoding="utf-8"))
        for banned in ("playing", "visits", "favorites", "like_ratio", "up_votes"):
            self.assertNotIn(banned, json.dumps(fiche))  # aucune métrique de succès
        self.assertTrue((dirs[0] / "icon.png").exists())
        # deuxième lot : aucun doublon avec des jeux déjà notés
        tmpl = json.loads((lot / "notes_modele.json").read_text(encoding="utf-8"))
        notes = []
        for i, t in enumerate(tmpl):
            s = 20 + i * 6
            notes.append({"universe_id": t["universe_id"], "art_direction": s, "concept_clarity": s, "hook": s,
                          "retention_design": s, "monetization_design": 150, "polish": s,  # 150 -> borné à 100
                          "visual_style": "cartoon" if i % 2 else "low-poly", "target_audience": "jeunes (9-12)",
                          "retention_hooks": ["progression", "Rebirth", "inconnu"] if i % 2 else "collection, gacha_rng"})
        (lot / "notes.json").write_text(json.dumps(notes), encoding="utf-8")
        self.assertEqual(review.import_notes(self.conn, lot / "notes.json"), 12)
        r0 = self.conn.execute("SELECT * FROM design_reviews WHERE universe_id=?", (notes[0]["universe_id"],)).fetchone()
        self.assertEqual(r0["monetization_design"], 100)
        self.assertAlmostEqual(r0["design_score"], round((20 * 90 + 100 * 10) / 100, 1))
        self.assertEqual(self.conn.execute("SELECT retention_hooks FROM design_reviews WHERE universe_id=?",
                                           (notes[1]["universe_id"],)).fetchone()[0], "progression,rebirth")
        self.assertEqual(review.design_score({"art_direction": 80}), None)  # trop peu de critères
        metrics.compute(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(design_score) FROM metrics").fetchone()[0], 12)
        lot2 = review.export_batch(self.conn, FakeClient(), 5, root, seed=4, log=lambda *a: None)
        ids2 = {json.loads((d / "fiche.json").read_text(encoding="utf-8"))["universe_id"] for d in lot2.iterdir() if d.is_dir()}
        self.assertFalse(ids2 & {t["universe_id"] for t in tmpl})
        self.assertEqual(lot2.name, "lot_002")

        app = App(str(self.path))
        try:
            gl = app.games({"sort": "design_score", "reviewed": "1", "limit": "50"})
            self.assertEqual(gl["total"], 12)
            self.assertIsNotNone(app.game(gl["rows"][0]["universe_id"])["review"])
            pr = app.proba({"metric": "playing", "threshold": "100", "dim": "hook_rebirth", "min_n": "1"})
            self.assertEqual({r["bucket"] for r in pr["detail"]["rows"]}, {"oui", "non", "non noté"})
            self.assertTrue(all(f["bucket"] != "non noté" for f in pr["top_factors"]))
            self.assertTrue(any(r["design"] is not None for r in app.genres({})["rows"]))
            genre = app.genre_list({})[0]["genre"]
            plan = app.plan({"genre": genre, "metric": "playing", "threshold": "1000"})
            self.assertEqual(plan["n_win"] + plan["n_lose"],
                             app.games({"genre": genre, "min_visits": "1", "limit": "1"})["total"])
            self.assertTrue(plan["numeric"] and plan["models"] and plan["badge_funnel"])
            self.assertTrue(plan["warnings"])  # peu de gagnants notés -> avertissement
            json.dumps(plan)
        finally:
            app.close()

    def test_auto_keywords(self):
        collect(self.conn, FakeClient())
        self.assertIn("simulator", discovery.auto_keywords(self.conn, 10))


if __name__ == "__main__":
    unittest.main()
