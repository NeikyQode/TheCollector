"""Bibliothèque de vidéos de devs Roblox (transcriptions YouTube) rangées en fiches par sujet.

Commande : python -m roblox_tracker videos [--max 120] [--sans-collecte] [--sans-recherche]

Étapes (toutes incrémentales, on ne retélécharge jamais une vidéo déjà lue) :
  1. trouver les vidéos : chaînes de videos_chaines.txt + recherches de videos_recherches.txt (yt-dlp)
  2. lire les transcriptions publiques (sous-titres YouTube, auto ou manuels)
  3. découper en passages de ~45 s et les ranger par sujet (boss, renaissance, prix des passes…)
  4. croiser avec la base TheCollector : jeux cités dans les vidéos + chiffres de la base par sujet
  5. écrire exports/bibliotheque_videos.html (+ .json pour Claude)

Dépendances (installées par lancer_videos.bat) : yt-dlp, youtube-transcript-api.
Base séparée : data/videos.db (n'interfère pas avec la collecte des jeux).
Usage personnel, à petit débit : pause de quelques secondes entre deux vidéos, arrêt net si YouTube bloque.
"""
from __future__ import annotations

import argparse
import html
import json
import random
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "videos.db"
GAMES_DB = ROOT / "data" / "roblox.db"
CHANNELS_FILE = ROOT / "videos_chaines.txt"
SEARCH_FILE = ROOT / "videos_recherches.txt"
OUT_HTML = ROOT / "exports" / "bibliotheque_videos.html"
OUT_JSON = ROOT / "exports" / "bibliotheque_videos.json"

LANGS = ["en", "en-US", "en-GB", "fr", "fr-FR"]
MIN_DURATION = 150        # on écarte les Shorts
MAX_DURATION = 2 * 3600   # et les longs lives
WINDOW = 45.0             # taille d'un passage (secondes)

# --------------------------------------------------------------------------- sujets
# Libellé de la fiche -> mots-clés (anglais surtout, les vidéos de devs sont presque toutes en anglais).
TOPICS: dict[str, list[str]] = {
    "Boss et combats de boss": ["boss", "bosses", "boss fight", "raid", "raids", "world boss"],
    "Renaissance (rebirth, prestige)": ["rebirth", "rebirths", "prestige", "ascend", "ascension", "renaissance"],
    "Prix des passes et produits": ["game pass", "gamepass", "gamepasses", "game passes", "developer product",
                                     "dev product", "dev products", "starter pack", "bundle", "vip", "price",
                                     "priced", "pricing", "cheap", "expensive", "robux"],
    "Monétisation et revenus": ["monetization", "monetize", "monetise", "revenue", "devex", "arppu", "arpdau",
                                "spender", "spenders", "payer", "payers", "conversion", "made $", "per month",
                                "premium payouts"],
    "Premières minutes (onboarding)": ["first minute", "first minutes", "first 5 minutes", "first five minutes",
                                        "first 30 seconds", "first session", "onboarding", "tutorial",
                                        "new player", "new players", "hook", "first impression"],
    "Rétention (J1, J7, retour)": ["retention", "d1", "d7", "d30", "day one", "day 1", "day 7", "come back",
                                   "comes back", "daily reward", "daily rewards", "streak", "playtime",
                                   "session length", "session time", "returning"],
    "Pub, sponsors et lancement": ["ads", "ad", "advert", "advertising", "sponsor", "sponsored", "sponsors",
                                   "ad credits", "campaign", "cpc", "cpm", "budget", "launch", "launched",
                                   "release day"],
    "Algorithme et recommandations": ["algorithm", "recommended", "recommendations", "home page", "homepage",
                                      "discovery", "engagement", "qualified", "qptr", "for you", "up next",
                                      "charts", "top trending"],
    "Vignettes et icônes": ["thumbnail", "thumbnails", "icon", "icons", "click through", "click-through", "ctr"],
    "Économie et progression": ["economy", "currency", "currencies", "inflation", "multiplier", "multipliers",
                                "progression", "upgrade", "upgrades", "grind", "grinding", "scaling",
                                "exponential", "cost", "costs", "balance", "balancing"],
    "Mises à jour et événements (live ops)": ["update", "updates", "live ops", "liveops", "event", "events",
                                              "limited time", "admin abuse", "weekly update", "season"],
    "Social et multijoueur": ["friends", "invite", "invites", "social", "multiplayer", "server", "servers",
                              "trading", "trade", "leaderboard", "leaderboards", "together"],
    "Idées et tendances": ["trend", "trends", "trending", "idea", "ideas", "clone", "clones", "copy",
                           "viral", "brainrot", "niche", "genre", "concept"],
    "Mobile": ["mobile", "phone", "phones", "touch", "tablet", "controls"],
    "Ragdoll, physique et coups": ["ragdoll", "punch", "punches", "physics", "knockback", "slap", "fling",
                                   "hit", "hits", "combat"],
    "Simulateur, entraînement, +1": ["simulator", "simulators", "training", "train", "strength", "stat",
                                     "stats", "+1", "idle", "afk", "auto click", "autoclick"],
    "Collection, index, chance (RNG)": ["index", "collection", "collect", "rng", "luck", "lucky", "rarity",
                                        "rare", "legendary", "egg", "eggs", "pet", "pets", "aura", "auras",
                                        "gacha", "roll", "rolls"],
}
# Mots trop généraux : ne comptent que s'ils sont accompagnés d'un autre mot du sujet dans le passage.
WEAK = {"ad", "update", "updates", "price", "cost", "costs", "hit", "hits", "stat", "stats", "train",
        "server", "servers", "together", "idea", "ideas", "copy", "hook", "event", "events", "collect",
        "rare", "roll", "rolls", "index", "balance", "launch", "launched", "budget", "campaign", "touch",
        "controls", "returning", "trade", "genre", "concept", "icon", "icons", "charts", "for you",
        "up next", "cheap", "expensive", "robux", "season", "lucky", "luck", "phone", "phones", "upgrade",
        "upgrades", "conversion", "per month", "made $", "come back", "comes back", "friends", "social",
        "day one", "day 1", "day 7", "engagement", "discovery", "qualified"}


def _compile_topics():
    out = {}
    for topic, words in TOPICS.items():
        pats = []
        for w in words:
            esc = re.escape(w.lower())
            left = r"(?<![a-z0-9])" if w[0].isalnum() else ""
            right = r"(?![a-z0-9])" if w[-1].isalnum() else ""
            pats.append((w, re.compile(left + esc + right)))
        out[topic] = pats
    return out


TOPIC_RX = _compile_topics()

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    query       TEXT PRIMARY KEY,
    channel_id  TEXT,
    name        TEXT,
    url         TEXT,
    resolved_at TEXT,
    last_listed TEXT,
    n_videos    INTEGER
);
CREATE TABLE IF NOT EXISTS videos (
    video_id     TEXT PRIMARY KEY,
    title        TEXT,
    channel      TEXT,
    channel_id   TEXT,
    upload_date  TEXT,
    duration     INTEGER,
    view_count   INTEGER,
    source       TEXT,
    found_at     TEXT,
    status       TEXT DEFAULT 'a_lire',
    lang         TEXT,
    fetched_at   TEXT,
    error        TEXT,
    n_words      INTEGER
);
CREATE TABLE IF NOT EXISTS segments (
    video_id TEXT NOT NULL,
    start    REAL NOT NULL,
    text     TEXT
);
CREATE INDEX IF NOT EXISTS idx_seg_video ON segments(video_id, start);
CREATE TABLE IF NOT EXISTS passages (
    video_id TEXT NOT NULL,
    topic    TEXT NOT NULL,
    start    REAL NOT NULL,
    score    REAL,
    words    TEXT,
    text     TEXT
);
CREATE INDEX IF NOT EXISTS idx_pass_topic ON passages(topic);
CREATE TABLE IF NOT EXISTS game_mentions (
    video_id    TEXT NOT NULL,
    universe_id INTEGER NOT NULL,
    game_name   TEXT,
    start       REAL,
    context     TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB_PATH  # lu au moment de l'appel (les tests changent DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=60)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def say(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- fichiers de réglage
def read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line)
    return out


def channel_url(entry: str) -> str | None:
    """Ligne du fichier -> URL de la page vidéos, ou None si c'est un nom à chercher."""
    e = entry.strip()
    if e.lower().startswith("nom:"):
        return None
    if e.startswith("@"):
        return f"https://www.youtube.com/{e}/videos"
    if re.fullmatch(r"UC[0-9A-Za-z_-]{22}", e):
        return f"https://www.youtube.com/channel/{e}/videos"
    if e.startswith("http"):
        e = e.rstrip("/")
        return e if e.endswith("/videos") else e + "/videos"
    return None


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# --------------------------------------------------------------------------- étape 1 : trouver les vidéos
def _ydl(extra: dict | None = None):
    import yt_dlp  # noqa: import tardif pour que le reste marche sans

    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True,
            "ignoreerrors": True, "sleep_interval_requests": 1}
    if extra:
        opts.update(extra)
    return yt_dlp.YoutubeDL(opts)


def _flat_entries(info) -> list[dict]:
    if not info:
        return []
    out = []
    for e in info.get("entries") or []:
        if not e:
            continue
        if e.get("_type") == "playlist" or (e.get("entries") is not None):
            out.extend(_flat_entries(e))
        else:
            out.append(e)
    return out


def _store_video(conn, e: dict, source: str, channel: str | None = None, channel_id: str | None = None) -> bool:
    vid = e.get("id")
    if not vid or len(vid) != 11:
        return False
    dur = e.get("duration")
    if dur is not None and (dur < MIN_DURATION or dur > MAX_DURATION):
        return False
    if "/shorts/" in (e.get("url") or ""):
        return False
    cur = conn.execute(
        "INSERT OR IGNORE INTO videos(video_id,title,channel,channel_id,upload_date,duration,view_count,source,found_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (vid, e.get("title"), e.get("channel") or e.get("uploader") or channel,
         e.get("channel_id") or channel_id, e.get("upload_date"), dur, e.get("view_count"), source, now()))
    if cur.rowcount == 0:  # déjà connue : on rafraîchit les vues
        conn.execute("UPDATE videos SET view_count=COALESCE(?,view_count) WHERE video_id=?", (e.get("view_count"), vid))
        return False
    return True


def resolve_name(conn, name: str, key: str | None = None) -> str | None:
    """'nom:Tizzy RBLX' -> URL de la chaîne, en cherchant une vidéo de cette chaîne."""
    key = key or f"nom:{name}"
    row = conn.execute("SELECT url FROM channels WHERE query=? AND url IS NOT NULL", (key,)).fetchone()
    if row:
        return row["url"]
    target = norm(name)
    with _ydl() as ydl:
        info = ydl.extract_info(f"ytsearch15:{name} roblox", download=False)
    for e in _flat_entries(info):
        if norm(e.get("channel") or e.get("uploader")) == target and e.get("channel_id"):
            url = f"https://www.youtube.com/channel/{e['channel_id']}/videos"
            conn.execute("INSERT OR REPLACE INTO channels(query,channel_id,name,url,resolved_at) VALUES(?,?,?,?,?)",
                         (key, e["channel_id"], e.get("channel"), url, now()))
            conn.commit()
            return url
    conn.execute("INSERT OR IGNORE INTO channels(query,resolved_at) VALUES(?,?)", (key, now()))
    conn.commit()
    return None


def discover(conn, per_channel: int = 150, per_search: int = 25, do_search: bool = True) -> dict:
    stats = {"chaines": 0, "chaines_introuvables": [], "nouvelles": 0}
    for entry in read_lines(CHANNELS_FILE):
        name = entry[4:].strip() if entry.lower().startswith("nom:") else entry
        try:
            url = channel_url(entry) or resolve_name(conn, name, entry)
        except Exception as ex:  # réseau, yt-dlp cassé…
            say(f"  ! {name} : {ex}")
            url = None
        if not url:
            stats["chaines_introuvables"].append(name)
            continue
        try:
            with _ydl({"playlistend": per_channel}) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as ex:
            say(f"  ! {name} : {ex}")
            stats["chaines_introuvables"].append(name)
            continue
        entries = _flat_entries(info)
        if not entries:
            stats["chaines_introuvables"].append(name)
            continue
        ch_name = (info or {}).get("channel") or (info or {}).get("uploader") or name
        ch_id = (info or {}).get("channel_id")
        new = sum(_store_video(conn, e, "chaine", ch_name, ch_id) for e in entries)
        conn.execute("INSERT INTO channels(query,channel_id,name,url,resolved_at,last_listed,n_videos) VALUES(?,?,?,?,?,?,?)"
                     " ON CONFLICT(query) DO UPDATE SET channel_id=excluded.channel_id, name=excluded.name,"
                     " url=excluded.url, last_listed=excluded.last_listed, n_videos=excluded.n_videos",
                     (entry, ch_id, ch_name, url, now(), now(), len(entries)))
        conn.commit()
        stats["chaines"] += 1
        stats["nouvelles"] += new
        say(f"  chaîne {ch_name} : {len(entries)} vidéos, {new} nouvelles")
        time.sleep(random.uniform(1.5, 3))
    if do_search:
        for q in read_lines(SEARCH_FILE):
            try:
                with _ydl() as ydl:
                    info = ydl.extract_info(f"ytsearch{per_search}:{q}", download=False)
            except Exception as ex:
                say(f"  ! recherche « {q} » : {ex}")
                continue
            new = 0
            for e in _flat_entries(info):
                if "roblox" not in (e.get("title") or "").lower():
                    continue  # recherche = on ne garde que ce qui parle explicitement de Roblox
                new += _store_video(conn, e, f"recherche:{q}")
            conn.commit()
            stats["nouvelles"] += new
            say(f"  recherche « {q} » : {new} nouvelles")
            time.sleep(random.uniform(1.5, 3))
    return stats


# --------------------------------------------------------------------------- étape 2 : transcriptions
class Blocked(Exception):
    pass


def _fetch_with_api(video_id: str):
    from youtube_transcript_api import YouTubeTranscriptApi

    try:
        from youtube_transcript_api import IpBlocked, RequestBlocked
        blocked_types: tuple = (IpBlocked, RequestBlocked)
    except ImportError:
        blocked_types = ()
    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            ft = api.fetch(video_id, languages=LANGS)
            lang = getattr(ft, "language_code", None)
            return [(s.start, s.text) for s in ft], lang
        rows = YouTubeTranscriptApi.get_transcript(video_id, languages=LANGS)  # ancienne version
        return [(r["start"], r["text"]) for r in rows], None
    except blocked_types as ex:  # type: ignore[misc]
        raise Blocked(type(ex).__name__)


def _fetch_with_ytdlp(video_id: str):
    """Plan B : sous-titres via yt-dlp (format json3)."""
    with _ydl({"extract_flat": False, "writesubtitles": True, "writeautomaticsub": True}) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    if not info:
        return None, None
    for pool in (info.get("subtitles") or {}, info.get("automatic_captions") or {}):
        for lang in LANGS:
            tracks = pool.get(lang) or []
            url = next((t["url"] for t in tracks if t.get("ext") == "json3"), None)
            if not url:
                continue
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
            segs = []
            for ev in data.get("events") or []:
                txt = "".join(s.get("utf8", "") for s in ev.get("segs") or []).strip()
                if txt:
                    segs.append((ev.get("tStartMs", 0) / 1000.0, txt))
            if segs:
                return segs, lang
    return None, None


def fetch_transcripts(conn, max_videos: int) -> dict:
    rows = conn.execute(
        "SELECT video_id, title FROM videos WHERE status='a_lire' OR (status='erreur' AND fetched_at < ?)"
        " ORDER BY CASE source WHEN 'chaine' THEN 0 ELSE 1 END, COALESCE(view_count,0) DESC LIMIT ?",
        (_days_ago(14), max_videos)).fetchall()
    stats = {"lues": 0, "sans_texte": 0, "erreurs": 0, "bloque": None}
    for i, r in enumerate(rows, 1):
        vid = r["video_id"]
        segs, lang, err = None, None, None
        try:
            segs, lang = _fetch_with_api(vid)
        except Blocked as ex:
            stats["bloque"] = str(ex)
            say(f"  YouTube limite les requêtes ({ex}). Arrêt pour aujourd'hui, la suite au prochain lancement.")
            break
        except Exception as ex:
            err = type(ex).__name__
            try:
                segs, lang = _fetch_with_ytdlp(vid)
            except Exception as ex2:
                err = f"{err} / {type(ex2).__name__}"
        if segs:
            conn.execute("DELETE FROM segments WHERE video_id=?", (vid,))
            conn.executemany("INSERT INTO segments(video_id,start,text) VALUES(?,?,?)",
                             [(vid, float(s), t.replace("\n", " ")) for s, t in segs])
            n_words = sum(len(t.split()) for _, t in segs)
            conn.execute("UPDATE videos SET status='lue', lang=?, fetched_at=?, error=NULL, n_words=? WHERE video_id=?",
                         (lang, now(), n_words, vid))
            stats["lues"] += 1
        else:
            status = "sans_texte" if err and ("Transcript" in err or "NoTranscript" in err) else ("erreur" if err else "sans_texte")
            conn.execute("UPDATE videos SET status=?, fetched_at=?, error=? WHERE video_id=?", (status, now(), err, vid))
            stats["sans_texte" if status == "sans_texte" else "erreurs"] += 1
        conn.commit()
        if i % 10 == 0:
            say(f"  {i}/{len(rows)} vidéos traitées")
        time.sleep(random.uniform(10, 20))  # YouTube bloque vite : ~17 vidéos à 3-6 s ont suffi le 14/11
    return stats


def _days_ago(n: int) -> str:
    return datetime.fromtimestamp(time.time() - n * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- étape 3 : passages par sujet
def windows(segs: list[tuple[float, str]], size: float = WINDOW):
    cur_start, buf = None, []
    for start, text in segs:
        if cur_start is None:
            cur_start = start
        if start - cur_start >= size and buf:
            yield cur_start, " ".join(buf)
            cur_start, buf = start, []
        buf.append(text)
    if buf:
        yield cur_start, " ".join(buf)


def score_window(text: str) -> dict[str, tuple[float, list[str]]]:
    low = text.lower()
    out = {}
    for topic, pats in TOPIC_RX.items():
        found = {}
        for w, rx in pats:
            n = len(rx.findall(low))
            if n:
                found[w] = n
        if not found:
            continue
        strong = [w for w in found if w not in WEAK]
        score = sum(min(n, 3) * (1.0 if w not in WEAK else 0.4) for w, n in found.items())
        distinct = len(found)
        if strong and (score >= 2 or distinct >= 2):
            out[topic] = (round(score, 2), sorted(found, key=lambda k: -found[k]))
    return out


def index_passages(conn) -> int:
    conn.execute("DELETE FROM passages")
    n = 0
    for v in conn.execute("SELECT video_id FROM videos WHERE status='lue'").fetchall():
        segs = [(r["start"], r["text"]) for r in
                conn.execute("SELECT start,text FROM segments WHERE video_id=? ORDER BY start", (v["video_id"],))]
        rows = []
        for start, text in windows(segs):
            for topic, (score, words) in score_window(text).items():
                rows.append((v["video_id"], topic, start, score, ", ".join(words[:5]), text))
        conn.executemany("INSERT INTO passages(video_id,topic,start,score,words,text) VALUES(?,?,?,?,?,?)", rows)
        n += len(rows)
    conn.commit()
    return n


# --------------------------------------------------------------------------- étape 4 : croisement avec la base
def open_games_db():
    if not GAMES_DB.exists():
        return None
    try:
        g = sqlite3.connect(f"file:{GAMES_DB}?mode=ro", uri=True, timeout=30)
        g.row_factory = sqlite3.Row
        g.execute("SELECT 1 FROM metrics LIMIT 1")
        return g
    except sqlite3.Error:
        return None


GENERIC_NAMES = {"untitled", "game", "obby", "tycoon", "simulator", "roblox", "the game", "update", "test"}


def clean_game_name(name: str) -> str:
    s = re.sub(r"[\[\(【].*?[\]\)】]", " ", name or "")
    s = re.sub(r"[^\w\s'!+&-]", " ", s)          # emoji, symboles
    s = re.sub(r"\b(update|new|upd|event|release|beta|alpha|x\d+)\b", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def find_game_mentions(conn, gdb, min_ccu: int = 300) -> int:
    conn.execute("DELETE FROM game_mentions")
    if gdb is None:
        conn.commit()
        return 0
    games = {}
    for r in gdb.execute(
            "SELECT g.universe_id, g.name, m.playing_avg FROM games g JOIN metrics m USING(universe_id)"
            " WHERE COALESCE(m.playing_avg, m.playing, 0) >= ?", (min_ccu,)):
        nm = clean_game_name(r["name"])
        key = nm.lower()
        if len(key) < 8 or len(key.split()) < 2 or key in GENERIC_NAMES:
            continue  # noms trop courts = trop de faux positifs
        if key not in games or (r["playing_avg"] or 0) > games[key][2]:
            games[key] = (r["universe_id"], nm, r["playing_avg"] or 0)
    if not games:
        conn.commit()
        return 0
    # une seule grosse regex (noms triés du plus long au plus court)
    keys = sorted(games, key=len, reverse=True)
    rx = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(k) for k in keys) + r")(?![a-z0-9])")
    n = 0
    for v in conn.execute("SELECT video_id FROM videos WHERE status='lue'").fetchall():
        segs = conn.execute("SELECT start,text FROM segments WHERE video_id=? ORDER BY start", (v["video_id"],)).fetchall()
        seen = set()
        for start, text in windows([(s["start"], s["text"]) for s in segs], 20):
            for m in rx.finditer(text.lower()):
                k = m.group(1)
                if k in seen:
                    continue
                seen.add(k)
                uid, nm, _ = games[k]
                conn.execute("INSERT INTO game_mentions VALUES(?,?,?,?,?)", (v["video_id"], uid, nm, start, text[:300]))
                n += 1
    conn.commit()
    return n


def base_facts(gdb) -> dict[str, list[str]]:
    """Quelques chiffres de la base TheCollector par sujet, pour confronter les conseils."""
    if gdb is None:
        return {}
    facts: dict[str, list[str]] = {}

    def q(sql, *a):
        try:
            return gdb.execute(sql, a).fetchall()
        except sqlite3.Error:
            return []

    ok = "COALESCE(m.playing_avg, m.playing, 0) >= 200"
    ko = "m.visits >= 300000 AND COALESCE(m.playing_avg, m.playing, 0) < 60"
    import statistics as _st
    grp: dict[str, list] = {"tient": [], "effondre": []}
    for r in q(f"""SELECT CASE WHEN {ok} THEN 'tient' ELSE 'effondre' END grp, m.n_passes np, m.price_median pm
                   FROM metrics m WHERE m.n_passes > 0 AND ({ok} OR {ko})"""):
        grp[r["grp"]].append((r["np"], r["pm"]))
    if grp["tient"] and grp["effondre"]:
        def desc(lst):
            prices = [pm for _, pm in lst if pm]
            return (len(lst), _st.median(n for n, _ in lst), _st.median(prices) if prices else 0)
        a, b = desc(grp["tient"]), desc(grp["effondre"])
        facts["Prix des passes et produits"] = [
            f"Jeux qui tiennent (≥ 200 joueurs en moyenne, {a[0]} jeux avec passes) : {a[1]:.0f} passes, prix médian {a[2]:.0f} R$.",
            f"Jeux effondrés (≥ 300k visites mais < 60 joueurs, {b[0]} jeux avec passes) : {b[1]:.0f} passes, prix médian {b[2]:.0f} R$.",
            "Médianes (le jeu du milieu), pour ne pas être faussé par les passes à des prix délirants."]
    rows = q(f"""SELECT CASE WHEN {ok} THEN 'tient' ELSE 'effondre' END grp, COUNT(*) n,
                        AVG(CASE WHEN EXISTS(SELECT 1 FROM badges b WHERE b.universe_id=m.universe_id
                             AND lower(b.name) LIKE '%rebirth%') THEN 1.0 ELSE 0 END) r,
                        AVG(CASE WHEN EXISTS(SELECT 1 FROM badges b WHERE b.universe_id=m.universe_id
                             AND lower(b.name) LIKE '%boss%') THEN 1.0 ELSE 0 END) b
                 FROM metrics m WHERE m.n_badges > 0 AND ({ok} OR {ko}) GROUP BY grp""")
    d = {r["grp"]: r for r in rows}
    if "tient" in d and "effondre" in d:
        facts["Renaissance (rebirth, prestige)"] = [
            f"Badge « rebirth » : {100*d['tient']['r']:.0f} % des jeux qui tiennent contre {100*d['effondre']['r']:.0f} % des jeux effondrés."]
        facts["Boss et combats de boss"] = [
            f"Badge « boss » : {100*d['tient']['b']:.0f} % des jeux qui tiennent contre {100*d['effondre']['b']:.0f} % des jeux effondrés."]
    rows = q(f"""SELECT CASE WHEN {ok} THEN 'tient' ELSE 'effondre' END grp, AVG(m.badge_2nd_ratio) r2
                 FROM metrics m WHERE m.badge_2nd_ratio IS NOT NULL AND ({ok} OR {ko}) GROUP BY grp""")
    d = {r["grp"]: r for r in rows}
    if "tient" in d and "effondre" in d and d["tient"]["r2"] is not None:
        facts["Rétention (J1, J7, retour)"] = [
            f"Part des joueurs qui décrochent le 2e badge : {100*d['tient']['r2']:.0f} % (jeux qui tiennent)"
            f" contre {100*(d['effondre']['r2'] or 0):.0f} % (effondrés). Indicateur indirect de rétention."]
    rows = q(f"""SELECT CASE WHEN {ok} THEN 'tient' ELSE 'effondre' END grp, AVG(m.days_since_update) du
                 FROM metrics m WHERE m.days_since_update IS NOT NULL AND ({ok} OR {ko}) GROUP BY grp""")
    d = {r["grp"]: r for r in rows}
    if "tient" in d and "effondre" in d:
        facts["Mises à jour et événements (live ops)"] = [
            f"Dernière mise à jour il y a {d['tient']['du']:.0f} jours en moyenne (jeux qui tiennent)"
            f" contre {d['effondre']['du']:.0f} jours (effondrés)."]
    return facts


def robux_mentions(conn) -> list[tuple[int, int]]:
    """Prix en Robux cités dans les vidéos (« 25 robux », « 99 R$ ») -> [(prix, nb de fois)]."""
    rx = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})*|\d+)\s*(?:robux|r\$)", re.I)
    counts: dict[int, int] = {}
    for r in conn.execute("SELECT text FROM passages WHERE topic='Prix des passes et produits'"):
        for m in rx.finditer(r["text"]):
            v = int(m.group(1).replace(",", ""))
            if 1 <= v <= 100000:
                counts[v] = counts.get(v, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]


# --------------------------------------------------------------------------- étape 5 : rapport
def ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def fmt_date(d: str | None) -> str:
    return f"{d[6:8]}/{d[4:6]}/{d[:4]}" if d and len(d) == 8 else "date ?"


def build_report(conn, facts: dict, per_topic: int = 40, run_stats: dict | None = None) -> dict:
    vids = {r["video_id"]: dict(r) for r in conn.execute("SELECT * FROM videos")}
    by_status: dict[str, int] = {}
    for v in vids.values():
        by_status[v["status"]] = by_status.get(v["status"], 0) + 1
    channels = conn.execute(
        "SELECT channel, COUNT(*) n, SUM(status='lue') lues FROM videos GROUP BY channel ORDER BY lues DESC, n DESC").fetchall()

    sheets = []
    for topic in TOPICS:
        rows = conn.execute("SELECT * FROM passages WHERE topic=? ORDER BY score DESC", (topic,)).fetchall()
        per_video: dict[str, int] = {}
        picked = []
        for r in rows:  # max 2 passages par vidéo pour varier les sources
            if per_video.get(r["video_id"], 0) >= 2:
                continue
            per_video[r["video_id"]] = per_video.get(r["video_id"], 0) + 1
            v = vids.get(r["video_id"], {})
            picked.append({"video_id": r["video_id"], "titre": v.get("title"), "chaine": v.get("channel"),
                           "date": fmt_date(v.get("upload_date")), "vues": v.get("view_count"),
                           "debut": ts(r["start"]),
                           "lien": f"https://youtu.be/{r['video_id']}?t={int(r['start'])}",
                           "mots": r["words"], "score": r["score"], "texte": r["text"]})
            if len(picked) >= per_topic:
                break
        sheets.append({"sujet": topic, "n_passages": len(rows),
                       "n_videos": len({r["video_id"] for r in rows}),
                       "base": facts.get(topic, []), "passages": picked})

    mentions = conn.execute(
        """SELECT game_name, universe_id, COUNT(DISTINCT video_id) n_videos, MIN(video_id) ex_video, MIN(start) ex_start
           FROM game_mentions GROUP BY universe_id ORDER BY n_videos DESC LIMIT 60""").fetchall()
    gdb = open_games_db()
    ment_out = []
    for m in mentions:
        ccu = likes = None
        if gdb is not None:
            g = gdb.execute("SELECT playing_avg, playing, like_ratio FROM metrics WHERE universe_id=?",
                            (m["universe_id"],)).fetchone()
            if g:
                ccu = g["playing_avg"] or g["playing"]
                likes = g["like_ratio"]
        ment_out.append({"jeu": m["game_name"], "universe_id": m["universe_id"], "n_videos": m["n_videos"],
                         "joueurs_moy": round(ccu) if ccu else None,
                         "likes": round(100 * likes) if likes else None,
                         "exemple": f"https://youtu.be/{m['ex_video']}?t={int(m['ex_start'] or 0)}"})
    report = {"genere_le": now(), "videos": by_status, "n_chaines": len(channels),
              "chaines": [{"chaine": c["channel"], "videos": c["n"], "lues": c["lues"]} for c in channels],
              "prix_cites_robux": robux_mentions(conn), "jeux_cites": ment_out, "fiches": sheets,
              "dernier_lancement": run_stats or {}}
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_HTML.write_text(render_html(report), encoding="utf-8")
    return report


def render_html(rep: dict) -> str:
    e = html.escape
    st = rep["videos"]
    toc = "".join(f'<a href="#s{i}">{e(s["sujet"])} <b>{s["n_videos"]}</b></a>' for i, s in enumerate(rep["fiches"]))
    parts = []
    for i, s in enumerate(rep["fiches"]):
        base = "".join(f"<li>{e(f)}</li>" for f in s["base"])
        base_html = f'<div class="base"><b>Ce que dit ta base TheCollector</b><ul>{base}</ul></div>' if base else ""
        items = "".join(
            f'<div class="p"><div class="src"><a href="{e(p["lien"])}" target="_blank">{e(p["chaine"] or "?")} · '
            f'{e(p["titre"] or "")} · à {p["debut"]}</a> <span>{p["date"]}'
            f'{" · " + format(p["vues"], ",").replace(",", " ") + " vues" if p["vues"] else ""}</span></div>'
            f'<div class="t">{e(p["texte"])}</div><div class="k">mots trouvés : {e(p["mots"] or "")}</div></div>'
            for p in s["passages"])
        parts.append(f'<section id="s{i}"><h2>{e(s["sujet"])}</h2><p class="meta">{s["n_passages"]} passages dans '
                     f'{s["n_videos"]} vidéos. Les plus denses en premier, 2 par vidéo au maximum.</p>{base_html}'
                     f'{items or "<p>Aucun passage pour le moment.</p>"}</section>')
    jeux = "".join(
        f'<tr><td>{e(j["jeu"])}</td><td>{j["n_videos"]}</td><td>{j["joueurs_moy"] if j["joueurs_moy"] is not None else "-"}</td>'
        f'<td>{str(j["likes"]) + " %" if j["likes"] is not None else "-"}</td><td><a href="{e(j["exemple"])}" target="_blank">écouter</a></td></tr>'
        for j in rep["jeux_cites"])
    prix = ", ".join(f"{p} R$ ({n} fois)" for p, n in rep["prix_cites_robux"]) or "aucun pour le moment"
    chaines = "".join(f'<tr><td>{e(c["chaine"] or "?")}</td><td>{c["videos"]}</td><td>{c["lues"] or 0}</td></tr>'
                      for c in rep["chaines"][:60])
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Bibliothèque vidéos</title>
<style>
:root{{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--mute:#6b6b70;--line:#e3e1dc;--acc:#2f5bd3;--base:#eef4e8}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16171a;--card:#202226;--ink:#ececee;--mute:#9a9aa2;--line:#33353b;--acc:#7da2ff;--base:#1f2a1d}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}}
main{{max-width:960px;margin:0 auto;padding:24px 16px}}
h1{{font-size:26px;margin:0 0 4px}} h2{{margin:36px 0 4px;font-size:20px}}
.meta,.src span,.k{{color:var(--mute);font-size:13px}}
.toc{{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0}} .toc a{{background:var(--card);border:1px solid var(--line);
border-radius:99px;padding:4px 10px;color:var(--ink);text-decoration:none;font-size:13px}}
.p{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}}
.src a{{color:var(--acc);font-weight:600;text-decoration:none}} .t{{margin:6px 0}}
.base{{background:var(--base);border-radius:10px;padding:10px 14px;margin:10px 0}} .base ul{{margin:4px 0 0 18px;padding:0}}
table{{border-collapse:collapse;width:100%;background:var(--card);font-size:14px}} td,th{{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}}
.wrap{{overflow-x:auto}}
</style></head><body><main>
<h1>Bibliothèque vidéos de devs Roblox</h1>
<p class="meta">Mise à jour le {e(rep["genere_le"][:10])} · {st.get("lue", 0)} vidéos lues · {st.get("a_lire", 0)} en attente ·
{st.get("sans_texte", 0)} sans texte · {rep["n_chaines"]} chaînes. Chaque passage = ce qui est dit dans la vidéo
(transcription automatique YouTube, peut contenir des fautes). Clique sur le lien pour l'écouter au bon moment.</p>
<div class="toc">{toc}<a href="#jeux">Jeux cités</a><a href="#chaines">Chaînes</a></div>
{''.join(parts)}
<h2 id="jeux">Jeux cités dans les vidéos (croisés avec ta base)</h2>
<p class="meta">Noms de jeux de ta base (≥ 300 joueurs en moyenne) retrouvés dans les transcriptions. Prix en Robux cités dans les vidéos : {e(prix)}.</p>
<div class="wrap"><table><tr><th>Jeu</th><th>Vidéos</th><th>Joueurs moy.</th><th>Likes</th><th></th></tr>{jeux}</table></div>
<h2 id="chaines">Chaînes</h2><div class="wrap"><table><tr><th>Chaîne</th><th>Vidéos trouvées</th><th>Lues</th></tr>{chaines}</table></div>
</main></body></html>"""


# --------------------------------------------------------------------------- commande
def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # titres avec emoji sur la console Windows
    except Exception:
        pass
    p = argparse.ArgumentParser(prog="roblox_tracker videos", description="Bibliothèque de vidéos de devs Roblox")
    p.add_argument("--max", type=int, default=25, help="Nombre max de transcriptions à lire par lancement")
    p.add_argument("--sans-collecte", action="store_true", help="Ne rien télécharger, refaire seulement les fiches")
    p.add_argument("--sans-recherche", action="store_true", help="Ne pas faire les recherches YouTube")
    p.add_argument("--par-chaine", type=int, default=150, help="Vidéos max listées par chaîne")
    args = p.parse_args(argv)

    conn = connect()
    run = {"debut": now()}
    if not args.sans_collecte:
        try:
            import yt_dlp  # noqa: F401
            import youtube_transcript_api  # noqa: F401
        except ImportError as ex:
            say(f"Module manquant ({ex.name}). Lance lancer_videos.bat, il l'installe tout seul.")
            return 1
        say("1/5 Recherche des vidéos (chaînes + recherches)…")
        run["decouverte"] = discover(conn, per_channel=args.par_chaine, do_search=not args.sans_recherche)
        say(f"2/5 Lecture des transcriptions (max {args.max})…")
        run["transcriptions"] = fetch_transcripts(conn, args.max)
    say("3/5 Rangement par sujet…")
    run["passages"] = index_passages(conn)
    say("4/5 Croisement avec la base des jeux…")
    gdb = open_games_db()
    run["mentions_jeux"] = find_game_mentions(conn, gdb)
    facts = base_facts(gdb)
    say("5/5 Écriture du rapport…")
    rep = build_report(conn, facts, run_stats=run)
    st = rep["videos"]
    say(f"Fini : {st.get('lue', 0)} vidéos lues, {st.get('a_lire', 0)} en attente, {run['passages']} passages rangés.")
    intro = (run.get("decouverte") or {}).get("chaines_introuvables")
    if intro:
        say("Chaînes introuvables (à corriger dans videos_chaines.txt) : " + ", ".join(intro))
    say(f"Rapport : {OUT_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
