"""Test hors ligne du module videos (fausse vidéo, vraie ou fausse base de jeux)."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from roblox_tracker import videos as V

def run(games_db=None):
    tmp = Path(tempfile.mkdtemp())
    V.DB_PATH = tmp / "videos.db"
    V.OUT_HTML = tmp / "out.html"; V.OUT_JSON = tmp / "out.json"
    if games_db: V.GAMES_DB = Path(games_db)
    else: V.GAMES_DB = tmp / "absent.db"
    conn = V.connect()
    V._store_video(conn, {"id": "abcdefghijk", "title": "How my Roblox game made $10k", "channel": "Test Dev",
                          "duration": 600, "view_count": 12345, "upload_date": "20261001"}, "chaine")
    assert not V._store_video(conn, {"id": "shortshort1", "title": "short", "duration": 30}, "chaine")
    lines = ["so the first thing is your rebirth system, rebirth should come in the first session",
             "and the boss fight at the end of each zone, players love a boss",
             "I priced my starter pack at 25 robux and the vip game pass at 99 robux",
             "retention is everything, your d1 retention should be above 8 percent",
             "we ran sponsored ads with a budget of 16 dollars per day on the ad credits",
             "in Boxing Battle Evolution and Punch Out Of Prison the ragdoll punch knockback is great"]
    segs = [(i * 20.0, t) for i, t in enumerate(lines * 3)]
    conn.executemany("INSERT INTO segments VALUES(?,?,?)", [("abcdefghijk", s, t) for s, t in segs])
    conn.execute("UPDATE videos SET status='lue' WHERE video_id='abcdefghijk'"); conn.commit()
    n = V.index_passages(conn)
    gdb = V.open_games_db()
    m = V.find_game_mentions(conn, gdb)
    facts = V.base_facts(gdb)
    rep = V.build_report(conn, facts)
    topics = {s["sujet"]: s["n_passages"] for s in rep["fiches"]}
    print("passages", n, "mentions", m); print({k: v for k, v in topics.items() if v})
    print("prix", rep["prix_cites_robux"]); print("jeux", rep["jeux_cites"][:5]); print("base", facts)
    assert topics["Renaissance (rebirth, prestige)"] > 0 and topics["Boss et combats de boss"] > 0
    assert topics["Prix des passes et produits"] > 0
    assert (25, 3) in rep["prix_cites_robux"] or any(p == 25 for p, _ in rep["prix_cites_robux"])
    assert V.OUT_HTML.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert V.channel_url("@TizzyRBLX") == "https://www.youtube.com/@TizzyRBLX/videos"
    assert V.channel_url("nom:Tizzy RBLX") is None
    print("OK", V.OUT_HTML)

if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else None)
