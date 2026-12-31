"""Prédiction des tendances : quels concepts montent, lesquels saturent, quoi faire ensuite.

Idée : avec peu de relevés (quelques jours), on reconstitue les vagues grâce à la DATE DE CRÉATION
des jeux. Pour chaque concept (mot-clé ou expression du titre) et chaque semaine de création :
  - l'OFFRE   = part des nouveaux jeux de la semaine qui reprennent le concept (les clones) ;
  - la RÉUSSITE = part de ces jeux qui atteignent >= HIT_CCU joueurs simultanés aujourd'hui ;
  - le LIFT   = réussite du concept / réussite de tous les jeux de la même semaine
                (corrige le fait que les jeux très récents n'ont pas encore eu le temps de grossir).

Cycle observé sur Roblox (2025-2026) :
  1. GRAINE      : 1 à 3 hits, presque aucun clone, lift très élevé.
  2. RUÉE        : les clones arrivent (offre x2 à x10 en 2-4 semaines), le lift reste > 1,5.
  3. SATURATION  : l'offre plafonne, le lift retombe vers 1 (ou moins) : les nouveaux venus échouent.
  4. INGRÉDIENT  : le concept ne marche plus seul mais se recombine avec la vague suivante
                   (ex. Steal a Brainrot -> Steal an Egg -> Break and Steal an Egg).

Commande : python -m roblox_tracker predict [--weeks 4] [--hit 1000] [--json fichier]
Les concepts se règlent dans CONCEPTS ci-dessous (expressions régulières sur le nom en minuscules).
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import re
import sqlite3

HIT_CCU = 1000

CONCEPTS: dict[str, str] = {
    "garden / grow": r"\bgarden|\bgrow\b",
    "brainrot": r"brainrot",
    "steal a ...": r"\bsteal",
    "egg (hatch/steal)": r"\beggs?\b|hatch",
    "+1 / every second": r"\+ ?1\b|every second|per second",
    "evolution": r"evolv|evolution",
    "ragdoll / physics": r"ragdoll|physics",
    "realistic crash / destruction": r"realistic|crash|destruction|wreck|demolition",
    "anomaly": r"anomal",
    "don't ... (rule horror)": r"\bdon'?t\b|\bdo not\b",
    "horror": r"horror|scary|horor|analog|liminal|backrooms|poolrooms",
    "job / shop / sell": r"\bsell\b|\bstore\b|\bshop\b|\brun a\b|business|motel|kiosk|cashier|\bshift\b|delivery",
    "draw / ideas / create": r"\bdraw|\bideas?\b|\bcreate\b|\bmaker\b|\bword\b",
    "raise / family / baby": r"\braise\b|family|\bbaby|adopt",
    "clean / sweep / wash": r"clean|sweep|wash|vacuum|shred",
    "throw / launch / kick": r"throw|launch|fling|\bkick\b",
    "build a ...": r"\bbuild (a|an|your|the)\b",
    "tower defense": r"tower defen|\btd\b",
    "incremental / idle": r"incremental|\bidle\b",
    "rng / dice / luck": r"\brng\b|dice|lucky|\bluck\b",
    "escape / survive": r"escape|surviv",
    "tsunami / disaster": r"tsunami|disaster|flood|\blava\b",
    "vehicles / driving": r"\bdriv|\bcars?\b|\bbikes?\b|scooter|\bmoto|\brally|tesla",
    "animals / pets": r"animals?\b|\bpets?\b",
    "dig / mine / break": r"\bdig\b|\bmine\b|mining|\bcut\b|\bbreak\b|smash|\bchop\b",
    "boxing / punch / slap": r"\bbox(ing)?\b|punch|slap|\bmma\b",
    "soccer / football": r"soccer|football",
    "squishy / asmr": r"squish|asmr",
    "climb / floors / tower": r"\bfloors?\b|stairs|climb",
    "99 nights / forest": r"\b99\b|nights in|forest",
}

STOP = set("a an the of and to in on for your my with be is it you de la le x vs or at by from new upd update "
           "fix beta alpha testing test release game roblox obby mini huge event".split())


def _tokens(name: str) -> set[str]:
    n = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", name.lower())
    n = re.sub(r"[^a-z0-9+' ]", " ", n)
    return {t for t in n.split() if t not in STOP and len(t) > 2 and not t.isdigit()}


def _ref_date(conn: sqlite3.Connection) -> dt.date:
    r = conn.execute("SELECT max(collected_at) FROM snapshots").fetchone()[0]
    return dt.date.fromisoformat(r[:10]) if r else dt.date.today()


def _load(conn: sqlite3.Connection, since: dt.date):
    q = """SELECT g.name, g.created, COALESCE(m.playing_peak, 0), COALESCE(m.playing, 0)
           FROM games g JOIN metrics m USING(universe_id)
           WHERE g.created >= ? AND g.name IS NOT NULL"""
    return conn.execute(q, (since.isoformat(),)).fetchall()


def _phase(share_old, share_mid, share_new, lift_old, lift_mid, hits_mid):
    growth = share_new / share_old if share_old > 0 else (9.9 if share_new > 0 else 0)
    if hits_mid == 0 and lift_old < 1:
        return "mort / sans succès", growth
    if share_mid < 1.0 and lift_mid >= 2 and hits_mid >= 1:
        return ("GRAINE (à prendre)" if growth < 2.5 else "RUÉE qui démarre"), growth
    if lift_mid >= 1.5 and growth >= 1.3:
        return "RUÉE (clones en cours)", growth
    if lift_mid >= 1.5:
        return "porteur et stable", growth
    if growth >= 1.1 and lift_mid < 1.2:
        return "SATURATION (trop de clones)", growth
    if growth < 0.8 and lift_mid < 1.2:
        return "déclin -> ingrédient", growth
    return "moyen", growth


def predict(conn: sqlite3.Connection, weeks: int = 4, hit_ccu: int = HIT_CCU) -> dict:
    """Retourne {concepts: [...], emergents: [...], graines: [...], meta: {...}}.

    Trois fenêtres de création, de la plus ancienne à la plus récente :
      old = il y a 3*weeks..2*weeks semaines (avant)
      mid = il y a 2*weeks..1 semaine (mûrs : on peut juger la réussite)
      new = la dernière semaine (trop jeunes pour juger la réussite, mais l'offre se mesure)
    """
    ref = _ref_date(conn)
    w = weeks
    b_old = ref - dt.timedelta(weeks=3 * w)
    b_mid = ref - dt.timedelta(weeks=2 * w)
    b_new = ref - dt.timedelta(weeks=1)
    rows = _load(conn, b_old)
    comp = {k: re.compile(v) for k, v in CONCEPTS.items()}

    def win(created):
        d = dt.date.fromisoformat(created[:10])
        return "old" if d < b_mid else "mid" if d < b_new else "new"

    tot = collections.Counter()
    tot_hit = collections.Counter()
    n = collections.defaultdict(collections.Counter)
    h = collections.defaultdict(collections.Counter)
    ccu = collections.Counter()
    tok_n = collections.defaultdict(collections.Counter)
    tok_h = collections.defaultdict(collections.Counter)
    best = {}
    for name, created, peak, playing in rows:
        wd = win(created)
        hit = peak >= hit_ccu
        tot[wd] += 1
        tot_hit[wd] += hit
        low = name.lower()
        for k, rx in comp.items():
            if rx.search(low):
                n[k][wd] += 1
                h[k][wd] += hit
                ccu[k] += playing
                if peak > best.get(k, (0, ""))[0]:
                    best[k] = (peak, name)
        for t in _tokens(name):
            tok_n[t][wd] += 1
            tok_h[t][wd] += hit

    base = {k: (tot_hit[k] / tot[k]) if tot[k] else 0 for k in ("old", "mid", "new")}

    def stats(nc, hc):
        sh = {k: 100 * nc[k] / tot[k] if tot[k] else 0 for k in ("old", "mid", "new")}
        lift = {k: ((hc[k] / nc[k]) / base[k]) if nc[k] and base[k] else 0 for k in ("old", "mid")}
        return sh, lift

    out = []
    for k in CONCEPTS:
        if sum(n[k].values()) < 5:
            continue
        sh, lift = stats(n[k], h[k])
        phase, growth = _phase(sh["old"], sh["mid"], sh["new"], lift["old"], lift["mid"], h[k]["mid"])
        # opportunité : réussite récente forte, peu d'offre, et pas déjà en chute
        opp = lift["mid"] * math.log1p(h[k]["mid"]) / math.sqrt(max(sh["mid"], 0.3))
        if lift["mid"] < lift["old"] * 0.6:
            opp *= 0.6  # la réussite s'effondre : vague en fin de course
        out.append({
            "concept": k, "phase": phase, "opportunite": round(opp, 2),
            "offre_avant_pct": round(sh["old"], 2), "offre_recente_pct": round(sh["mid"], 2),
            "offre_7j_pct": round(sh["new"], 2), "croissance_offre": round(growth, 2),
            "lift_avant": round(lift["old"], 2), "lift_recent": round(lift["mid"], 2),
            "hits_avant": h[k]["old"], "hits_recents": h[k]["mid"], "jeux": sum(n[k].values()),
            "joueurs_now": ccu[k], "meilleur_jeu": best.get(k, (0, ""))[1], "meilleur_pic": best.get(k, (0, ""))[0],
        })
    out.sort(key=lambda r: -r["opportunite"])

    covered = re.compile("|".join(CONCEPTS.values()))
    emerg = []
    for t, nc in tok_n.items():
        hc = tok_h[t]
        if hc["mid"] < 2 or nc["mid"] < 4 or covered.search(t):
            continue
        sh, lift = stats(nc, hc)
        if lift["mid"] >= 2.5:
            emerg.append({"mot": t, "lift_recent": round(lift["mid"], 2), "hits_recents": hc["mid"],
                          "jeux_recents": nc["mid"], "offre_7j": nc["new"]})
    emerg.sort(key=lambda r: -(r["lift_recent"] * math.log1p(r["hits_recents"])))

    seeds = []
    young = ref - dt.timedelta(days=35)
    for name, created, peak, playing in rows:
        if created[:10] >= young.isoformat() and peak >= 5 * hit_ccu:
            low = name.lower()
            seeds.append({"jeu": name, "cree": created[:10], "pic": peak,
                          "concepts_connus": [k for k, rx in comp.items() if rx.search(low)] or ["(nouveau ?)"]})
    seeds.sort(key=lambda r: -r["pic"])
    return {
        "meta": {"date_ref": ref.isoformat(), "fenetre_semaines": w, "seuil_hit": hit_ccu,
                 "jeux_analyses": sum(tot.values()), "reussite_base_pct": {k: round(100 * v, 1) for k, v in base.items()}},
        "concepts": out, "emergents": emerg[:25], "graines": seeds[:30],
    }


def print_report(res: dict) -> None:
    m = res["meta"]
    print(f"Référence {m['date_ref']} | {m['jeux_analyses']} jeux créés analysés | hit = >= {m['seuil_hit']} joueurs")
    print(f"Réussite de base (tous jeux) : {m['reussite_base_pct']}\n")
    hdr = f"{'concept':32} {'phase':28} {'opp':>5} {'offre%':>13} {'croiss':>6} {'lift':>10} {'hits':>7}"
    print(hdr)
    print("-" * len(hdr))
    for r in res["concepts"]:
        print(f"{r['concept'][:32]:32} {r['phase'][:28]:28} {r['opportunite']:5.2f} "
              f"{r['offre_avant_pct']:4.1f}>{r['offre_recente_pct']:4.1f}>{r['offre_7j_pct']:4.1f} {r['croissance_offre']:6.2f} "
              f"{r['lift_avant']:4.1f}>{r['lift_recent']:4.1f} {r['hits_avant']:3}>{r['hits_recents']:<3}")
    print("\nMots émergents hors concepts connus (lift >= 2,5) :")
    for e in res["emergents"][:15]:
        print(f"  {e['mot']:18} lift {e['lift_recent']:4.1f}  hits {e['hits_recents']}  jeux {e['jeux_recents']}  clones 7j {e['offre_7j']}")
    print("\nGraines (jeux de moins de 35 jours, pic >= 5x le seuil) :")
    for s in res["graines"][:20]:
        print(f"  {s['cree']}  {s['pic']:>7}  {s['jeu'][:45]:45}  {', '.join(s['concepts_connus'])}")


def save_json(res: dict, path: str) -> None:
    import os
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
