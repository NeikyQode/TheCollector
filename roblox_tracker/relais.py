"""Relais serveur -> PC : le serveur collecte 24 h/24 et ne garde que les derniers jours ;
le PC récupère seulement ce qui est NOUVEAU quand il s'allume, et garde tout l'historique.

Côté serveur :
  python -m roblox_tracker relais exporter --snap N --run N --sort N --depuis ISO --sortie f.db
  python -m roblox_tracker relais ack --snap N --sort N      (le PC confirme ce qu'il a bien reçu)
  python -m roblox_tracker relais nettoyer [--jours 8]       (efface ce que le PC a confirmé ET qui a + de 8 jours)
Côté PC :
  python -m roblox_tracker relais importer f.db              (fusionne dans data/roblox.db, met à jour data/relais.json)
  python -m roblox_tracker relais init                       (point de départ = la base actuelle du PC)

Le serveur garde le catalogue (jeux, passes, badges, créateurs : il en a besoin pour collecter)
et 8 jours de relevés. Sa base reste donc à peu près de la même taille.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "roblox.db"
ETAT = ROOT / "data" / "relais.json"      # côté PC : jusqu'où on a reçu
ACK = ROOT / "data" / "relais_ack.json"   # côté serveur : ce que le PC a confirmé


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _max(c: sqlite3.Connection, sql: str) -> int:
    return c.execute(sql).fetchone()[0] or 0


def etat_initial(db: Path = DB) -> dict:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=120)
    e = {"snap": _max(c, "SELECT MAX(id) FROM snapshots"), "run": _max(c, "SELECT MAX(id) FROM runs"),
         "sort": _max(c, "SELECT MAX(rowid) FROM sort_appearances"), "depuis": _now()}
    c.close()
    e["base_run"] = e["run"]  # runs <= base_run ont le même numéro sur le PC et le serveur (copie d'origine)
    return e


# ------------------------------------------------------------------ serveur

def exporter(snap: int, run: int, sort: int, depuis: str, sortie: Path, db: Path = DB) -> dict:
    # marge d'1 h sur les dates : les mises à jour sont des remplacements, un doublon ne coûte rien
    d = (dt.datetime.fromisoformat(depuis) - dt.timedelta(hours=1)).isoformat()
    sortie.unlink(missing_ok=True)
    o = sqlite3.connect(f"file:{sortie}", uri=True, timeout=120)
    o.execute("ATTACH DATABASE ? AS s", (f"file:{db}?mode=ro",))
    o.execute("BEGIN")
    q = [
        ("snapshots", "SELECT * FROM s.snapshots WHERE id > ?", (snap,)),
        ("sort_appearances", "SELECT rowid AS rid, * FROM s.sort_appearances WHERE rowid > ?", (sort,)),
        ("games", "SELECT * FROM s.games WHERE last_seen >= ? OR first_seen >= ?", (d, d)),
        ("game_sources", "SELECT * FROM s.game_sources WHERE first_at >= ?", (d,)),
        ("enrich", "SELECT * FROM s.enrich WHERE enriched_at >= ?", (d,)),
        ("creators", "SELECT * FROM s.creators WHERE info_at IS NULL OR info_at >= ? OR expanded_at >= ?", (d, d)),
    ]
    for t, sql, p in q:
        o.execute(f"CREATE TABLE {t} AS {sql}", p)
    o.execute("CREATE TABLE passes AS SELECT * FROM s.passes WHERE universe_id IN (SELECT universe_id FROM enrich)")
    o.execute("CREATE TABLE badges AS SELECT * FROM s.badges WHERE universe_id IN (SELECT universe_id FROM enrich)")
    o.execute("""CREATE TABLE runs AS SELECT * FROM s.runs WHERE id > ? OR finished_at IS NULL
                 OR id IN (SELECT run_id FROM snapshots UNION SELECT run_id FROM sort_appearances)""", (run,))
    meta = {"snap": max(snap, _max(o, "SELECT MAX(id) FROM snapshots")),
            "run": max(run, _max(o, "SELECT MAX(id) FROM runs")),
            "sort": max(sort, _max(o, "SELECT MAX(rid) FROM sort_appearances")),
            "depuis": _now()}
    meta["n"] = {t: o.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("snapshots", "sort_appearances", "runs", "games", "enrich", "passes", "badges", "creators", "game_sources")}
    o.execute("CREATE TABLE meta(v TEXT)")
    o.execute("INSERT INTO meta VALUES (?)", (json.dumps(meta),))
    o.commit()
    o.execute("DETACH DATABASE s")
    o.close()
    return meta


def ack(snap: int, sort: int) -> None:
    ACK.write_text(json.dumps({"snap": snap, "sort": sort, "date": _now()}), encoding="utf-8")


def nettoyer(jours: int = 8, db: Path = DB) -> int:
    """Efface les relevés que le PC a confirmés ET qui ont plus de N jours (par petits paquets)."""
    if not ACK.exists():
        print("Pas encore de confirmation du PC : rien n'est effacé.")
        return 0
    a = json.loads(ACK.read_text(encoding="utf-8"))
    limite = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=jours)).replace(microsecond=0).isoformat()
    c = sqlite3.connect(db, timeout=120)
    total = 0
    for sql, borne in (("DELETE FROM snapshots WHERE id IN (SELECT id FROM snapshots WHERE id <= ? AND collected_at < ? LIMIT 20000)", a["snap"]),
                       ("DELETE FROM sort_appearances WHERE rowid IN (SELECT rowid FROM sort_appearances WHERE rowid <= ? AND collected_at < ? LIMIT 20000)", a["sort"])):
        while True:
            n = c.execute(sql, (borne, limite)).rowcount
            c.commit()
            total += n
            if n < 20000:
                break
            time.sleep(1)  # laisse la collecte écrire entre deux paquets
    c.close()
    print(f"{total} lignes anciennes effacées (déjà sur le PC). La place libérée est réutilisée par la base.")
    return total


# ------------------------------------------------------------------ PC

def _colonnes(c: sqlite3.Connection, schema: str, t: str) -> list[str]:
    return [r[1] for r in c.execute(f"PRAGMA {schema}.table_info({t})")]


def importer(fichier: Path, db: Path = DB) -> dict:
    if not ETAT.exists():
        sys.exit("data/relais.json manquant : lance d'abord « relais init » (fait par l'installation du serveur).")
    etat = json.loads(ETAT.read_text(encoding="utf-8"))
    c = sqlite3.connect(db, timeout=120)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS relais_runs (server_id INTEGER PRIMARY KEY, pc_id INTEGER NOT NULL)")
    c.execute("ATTACH DATABASE ? AS x", (str(fichier),))
    meta = json.loads(c.execute("SELECT v FROM x.meta").fetchone()[0])
    if meta["snap"] < etat["snap"]:
        sys.exit("Ce fichier est plus ancien que ce que le PC a déjà : rien n'est importé.")
    c.execute("BEGIN IMMEDIATE")
    try:
        # 1. runs : même numéro si le run existait avant l'installation, sinon nouveau numéro sur le PC
        rcols = [k for k in _colonnes(c, "x", "runs") if k != "id"]
        carte = dict(c.execute("SELECT server_id, pc_id FROM relais_runs"))
        for row in c.execute(f"SELECT id, {', '.join(rcols)} FROM x.runs ORDER BY id").fetchall():
            sid, vals = row[0], row[1:]
            if sid in carte:
                c.execute(f"UPDATE runs SET {', '.join(k + '=?' for k in rcols)} WHERE id=?", (*vals, carte[sid]))
                continue
            if sid <= etat.get("base_run", 0):
                pc = sid
                c.execute(f"UPDATE runs SET {', '.join(k + '=?' for k in rcols)} WHERE id=?", (*vals, pc))
            else:
                pc = c.execute(f"INSERT INTO runs({', '.join(rcols)}) VALUES ({', '.join('?' * len(rcols))})", vals).lastrowid
            c.execute("INSERT INTO relais_runs VALUES (?, ?)", (sid, pc))
            carte[sid] = pc
        # 2. relevés (nouveaux numéros, run traduit)
        for t, enlever in (("snapshots", {"id"}), ("sort_appearances", {"rid"})):
            cols = [k for k in _colonnes(c, "x", t) if k not in enlever]
            sel = ", ".join("m.pc_id" if k == "run_id" else f"t.{k}" for k in cols)
            c.execute(f"INSERT INTO {t}({', '.join(cols)}) SELECT {sel} FROM x.{t} t "
                      f"JOIN relais_runs m ON m.server_id = t.run_id")
        # 3. catalogue : remplacement ligne par ligne
        for t in ("games", "game_sources", "enrich", "passes", "badges", "creators"):
            cols = [k for k in _colonnes(c, "x", t) if k in set(_colonnes(c, "main", t))]
            if t == "games":  # garder la 1re date où le PC a vu le jeu
                c.execute(f"""INSERT INTO games({', '.join(cols)}) SELECT {', '.join(cols)} FROM x.games WHERE true
                              ON CONFLICT(universe_id) DO UPDATE SET
                              {', '.join(f'{k}=excluded.{k}' for k in cols if k not in ('universe_id', 'first_seen'))},
                              first_seen=MIN(games.first_seen, excluded.first_seen)""")
            else:
                c.execute(f"INSERT OR REPLACE INTO {t}({', '.join(cols)}) SELECT {', '.join(cols)} FROM x.{t}")
        c.commit()
    except Exception:
        c.rollback()
        raise
    c.execute("DETACH DATABASE x")
    c.close()
    ETAT.write_text(json.dumps({**etat, **{k: meta[k] for k in ("snap", "run", "sort", "depuis")}}), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="roblox_tracker relais")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("exporter")
    for k in ("--snap", "--run", "--sort"):
        e.add_argument(k, type=int, required=True)
    e.add_argument("--depuis", required=True)
    e.add_argument("--sortie", required=True)
    a = sub.add_parser("ack")
    a.add_argument("--snap", type=int, required=True)
    a.add_argument("--sort", type=int, required=True)
    n = sub.add_parser("nettoyer")
    n.add_argument("--jours", type=int, default=8)
    i = sub.add_parser("importer")
    i.add_argument("fichier")
    sub.add_parser("init")
    sub.add_parser("etat")
    args = p.parse_args(argv)
    if args.cmd == "exporter":
        m = exporter(args.snap, args.run, args.sort, args.depuis, Path(args.sortie))
        print(json.dumps(m))
    elif args.cmd == "ack":
        ack(args.snap, args.sort)
    elif args.cmd == "nettoyer":
        nettoyer(args.jours)
    elif args.cmd == "importer":
        m = importer(Path(args.fichier))
        print("Reçu du serveur :", ", ".join(f"{v} {k}" for k, v in m["n"].items()))
    elif args.cmd == "init":
        e = etat_initial()
        ETAT.write_text(json.dumps(e), encoding="utf-8")
        print(json.dumps(e))
    elif args.cmd == "etat":
        print(ETAT.read_text(encoding="utf-8") if ETAT.exists() else "pas d'état")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
