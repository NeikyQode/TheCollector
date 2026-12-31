"""Bibliothèque de mécaniques : chiffres de chaque mécanique, recalculés tout seuls après chaque cycle de collecte.

Pour chaque mécanique (repérée par mots-clés dans le titre, la description, les noms de passes et de badges) :
  - n          : nombre de jeux de la fenêtre qui l'utilisent ;
  - taux       : part de ces jeux qui TIENNENT (>= 200 joueurs simultanés en moyenne) ;
  - ratio      : taux avec / taux sans, À SOIN ÉGAL (Mantel-Haenszel par strates passes/badges/description) ;
                 > 1 = la mécanique aide, < 1 = elle est associée aux échecs. Corrélation, pas preuve.
  - tendance   : même ratio sur les jeux créés ces 90 derniers jours ;
  - exemples   : les 3 jeux récents qui l'utilisent et ont le plus de joueurs.
Fenêtre : jeux créés depuis 18 mois avec >= 300 000 visites (les ratés comptent).
Sorties : exports/mecaniques.json (dernier état) + data/mecaniques_historique.jsonl (un état par calcul)
et la liste des changements depuis le calcul précédent (ratio qui bouge de 0,15 ou plus).

Commande : python -m roblox_tracker mecaniques
Les mécaniques se règlent dans MECANIQUES ci-dessous (expressions régulières, texte en minuscules).
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIENT = 200            # joueurs simultanés moyens pour dire qu'un jeu tient
VISITES_MIN = 300_000
MOIS = 18
RECENT_JOURS = 90
SEUIL_CHANGEMENT = 0.15

MECANIQUES: dict[str, str] = {
    "renaissance": r"rebirth|prestige|reborn|ascen",
    "tirage / RNG": r"\brng\b|\broll\b|spin|lucky|\bluck\b|1 in \d|chance",
    "oeufs / pets": r"\begg|\bpets?\b",
    "index / collection": r"\bindex\b|collect (them )?all|collection",
    "argent hors ligne": r"offline",
    "cadeaux de temps / quotidien": r"gift|playtime reward|free reward|daily",
    "boss": r"\bboss",
    "codes": r"\bcodes?\b",
    "passe x2": r"\b2x\b|\bx2\b|double",
    "auto (farm, clic...)": r"auto ?(click|farm|collect|train|roll|hatch)|\bauto\b",
    "classement": r"leaderboard|top players|\brank",
    "mutations": r"mutat",
    "base / parcelle / jardin": r"\bbase\b|\bplot\b|garden|tycoon",
    "voler (steal)": r"\bsteal",
    "+1 par seconde": r"\+ ?1 |every second|per second",
    "entraînement / stat": r"\btrain|strength|pull.?up|\blift|muscle",
    "ragdoll / physique": r"ragdoll|physics",
    "lancer": r"\bthrow|launch|yeet|fling",
    "évolution / niveaux": r"evolv|evolution|level ?up",
    "échange (trade)": r"\btrad(e|ing)\b",
    "événements / météo": r"weather|\bevent|meteor|storm",
    "zones / mondes": r"\bzones?\b|\bworlds?\b|\bislands?\b",
    "quêtes": r"quest|mission",
    "coop / amis": r"friends?|co-?op|together|\bduo\b",
    "VIP": r"\bvip\b",
    "sauvegarde": r"\bsave",
}

PASSES: dict[str, str] = {
    "x2 argent": r"(2x|x2|double).*(cash|money|coin|gold|gem)|(cash|money|coin).*(2x|x2)",
    "x2 chance": r"(2x|x2|double|super|mega).*luck|luck.*(2x|x2)|lucky",
    "x2 stat / vitesse": r"(2x|x2|double).*(speed|strength|power|xp|train|damage|walk)",
    "VIP": r"\bvip\b",
    "auto": r"\bauto",
    "place / stockage": r"slot|storage|space|inventory|bigger|garden|backpack",
    "cosmétique (trail, aura...)": r"trail|aura|title|\btag\b|glow|color|skin|effect",
    "starter pack": r"starter|\bpack\b|bundle",
    "passer / instantané": r"skip|instant|teleport|unlock all",
    "admin / troll": r"admin|troll|fling|nuke|kill",
}


def _charger_brut(conn: sqlite3.Connection):
    depuis = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30 * MOIS)).strftime("%Y-%m-%d")
    recent = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=RECENT_JOURS)).strftime("%Y-%m-%d")
    passes = collections.defaultdict(list)
    for u, n, p in conn.execute("SELECT universe_id, name, price FROM passes"):
        passes[u].append(((n or "").lower(), p))
    badges = collections.defaultdict(list)
    for u, n in conn.execute("SELECT universe_id, name FROM badges"):
        badges[u].append((n or "").lower())
    jeux = []
    q = """SELECT g.universe_id, g.name, COALESCE(g.description,''), g.created, m.playing_avg, m.visits, g.max_players
           FROM games g JOIN metrics m ON m.universe_id = g.universe_id
           WHERE g.created >= ? AND m.visits >= ? AND m.playing_avg IS NOT NULL"""
    for u, nom, desc, cree, moy, vis, serveur in conn.execute(q, (depuis, VISITES_MIN)):
        p, b = passes.get(u, []), badges.get(u, [])
        texte = " ".join([(nom or "").lower(), desc.lower()] + [x for x, _ in p] + b)
        strate = (min(len(p), 10) // 4, min(len(b), 10) // 4, min(len(desc), 1200) // 400)
        jeux.append({"u": u, "nom": nom or "", "moy": moy, "tient": moy >= TIENT, "texte": texte,
                     "strate": strate, "recent": (cree or "") >= recent, "passes": p,
                     "serveur": serveur, "desc_len": len(desc)})
    return jeux


_charger = _charger_brut


def _ratio(jeux, a_la_meca) -> float | None:
    """Rapport de Mantel-Haenszel : taux avec / taux sans, à soin égal (même strate de budget)."""
    S = collections.defaultdict(lambda: [0, 0, 0, 0])
    for j, w in zip(jeux, a_la_meca):
        k = S[j["strate"]]
        if w:
            k[0] += j["tient"]; k[1] += 1
        else:
            k[2] += j["tient"]; k[3] += 1
    num = den = 0.0
    for a, n1, c, n0 in S.values():
        if n1 and n0:
            N = n1 + n0
            num += a * n0 / N
            den += c * n1 / N
    return round(num / den, 2) if den else None


def calculer(conn: sqlite3.Connection) -> dict:
    t0 = time.monotonic()
    jeux = _charger(conn)
    if not jeux:
        return {"jeux": 0}
    recents = [j for j in jeux if j["recent"]]
    res = {"calcule_le": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "jeux": len(jeux),
           "taux_base": round(100 * sum(j["tient"] for j in jeux) / len(jeux), 1),
           "jeux_recents": len(recents),
           "taux_base_recents": round(100 * sum(j["tient"] for j in recents) / len(recents), 1) if recents else None,
           "mecaniques": {}, "passes": {}}
    for nom, rx in MECANIQUES.items():
        r = re.compile(rx)
        w = [bool(r.search(j["texte"])) for j in jeux]
        avec = [j for j, x in zip(jeux, w) if x]
        if len(avec) < 30:
            continue
        wr = [x for j, x in zip(jeux, w) if j["recent"]]
        ex = sorted((j for j in avec if j["recent"]), key=lambda j: -j["moy"])[:3]
        res["mecaniques"][nom] = {
            "n": len(avec), "taux": round(100 * sum(j["tient"] for j in avec) / len(avec), 1),
            "ratio": _ratio(jeux, w),
            "ratio_recent": _ratio(recents, wr) if sum(wr) >= 30 else None,
            "n_recent": sum(wr),
            "exemples": [{"nom": j["nom"][:60], "joueurs": round(j["moy"])} for j in ex]}
    tiennent = [j for j in jeux if j["tient"]]
    for nom, rx in PASSES.items():
        r = re.compile(rx)
        prix = [min(p for n, p in j["passes"] if p and r.search(n)) for j in tiennent
                if any(p and r.search(n) for n, p in j["passes"])]
        avec = [j for j in jeux if any(p and r.search(n) for n, p in j["passes"])]
        prix.sort()
        res["passes"][nom] = {
            "part_des_jeux_qui_tiennent": round(100 * len(prix) / len(tiennent), 1) if tiennent else None,
            "prix_median": prix[len(prix) // 2] if prix else None,
            "taux": round(100 * sum(j["tient"] for j in avec) / len(avec), 1) if avec else None}
    res["duree_s"] = round(time.monotonic() - t0, 1)
    return res


def changements(avant: dict | None, apres: dict) -> list[str]:
    if not avant:
        return []
    out = []
    for nom, m in apres.get("mecaniques", {}).items():
        a = avant.get("mecaniques", {}).get(nom)
        if a and a.get("ratio") and m.get("ratio") and abs(m["ratio"] - a["ratio"]) >= SEUIL_CHANGEMENT:
            out.append(f"{nom} : ratio {a['ratio']} -> {m['ratio']}")
        ra, rb = (a or {}).get("ratio_recent"), m.get("ratio_recent")
        if ra and rb and abs(rb - ra) >= SEUIL_CHANGEMENT:
            out.append(f"{nom} (jeux récents) : ratio {ra} -> {rb}")
    return out


def mettre_a_jour(conn: sqlite3.Connection, root: Path = ROOT) -> dict:
    """Recalcule, écrit exports/mecaniques.json et ajoute une ligne à l'historique."""
    sortie = root / "exports" / "mecaniques.json"
    hist = root / "data" / "mecaniques_historique.jsonl"
    avant = None
    if sortie.exists():
        try:
            avant = json.loads(sortie.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            avant = None
    res = calculer(conn)
    res["changements"] = changements(avant, res)
    try:  # recette par thème, même cycle
        from . import themes
        themes.mettre_a_jour(conn, root)
    except Exception as e:  # noqa: BLE001
        res["erreur_themes"] = str(e)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    tmp = sortie.with_suffix(".tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(sortie)
    hist.parent.mkdir(parents=True, exist_ok=True)
    with hist.open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: res[k] for k in ("calcule_le", "jeux", "taux_base", "mecaniques")},
                           ensure_ascii=False) + "\n")
    return res


def afficher(res: dict) -> None:
    print(f"Mécaniques ({res.get('calcule_le')}) : {res.get('jeux')} jeux, {res.get('taux_base')} % tiennent "
          f"(récents : {res.get('taux_base_recents')} %)")
    for nom, m in sorted(res.get("mecaniques", {}).items(), key=lambda kv: -(kv[1]["ratio"] or 0)):
        print(f"  {nom:32} n={m['n']:>5}  tient {m['taux']:>5} %  ratio {m['ratio']}  récents {m['ratio_recent']}")
    for c in res.get("changements", []):
        print("  CHANGEMENT :", c)
