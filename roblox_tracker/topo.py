"""Topo automatique : on donne un objectif, TheCollector sort le dossier complet du thème (0 token).

Commande : python -m roblox_tracker topo "jeu 16+ mobile ragdoll, 2 semaines"
           python -m roblox_tracker topo --theme "jardin / ferme"

Le topo rassemble, pour le thème trouvé dans l'objectif :
  - la recette du thème (ce que font les jeux qui tiennent, et pas ceux qui échouent) ;
  - les mécaniques qui montent ou baissent sur tout le marché (90 derniers jours) ;
  - les 8 leaders du thème : chiffres, description, boutique avec prix, parcours (badges), images officielles ;
  - les wikis lus (si le module wikis est passé), avec leurs tableaux ;
  - la DA : planche et palette du thème, icônes recolorées (dossier machine/ du projet) ;
  - les règles du projet et les étapes suivantes pour Claude.
Sorties : exports/topos/<date>-<thème>.html (à ouvrir dans le navigateur) et .md (à donner à Claude).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sqlite3
import unicodedata
import urllib.request
from pathlib import Path

from .themes import THEMES

ROOT = Path(__file__).resolve().parent.parent
MACHINE = ROOT / "machine"  # copie du dossier machine/ du projet (da/, ui/icones/themes/)

# mots de l'objectif (français ou anglais) -> thème
SYNONYMES = {
    "ragdoll / physique": r"ragdoll|physique|physics|chute|tomber|crash|cascad",
    "jardin / ferme": r"jardin|ferme|plante|graine|garden|farm|seed|plant",
    "entraînement / muscle / boxe": r"entra[iî]n|muscle|boxe|frapp|coup de poing|punch|gym|force",
    "ville / prison / crime": r"ville|prison|police|crime|braquage|heist|city",
    "pêche / océan": r"p[eê]che|poisson|oc[ée]an|mer\b|fish|bateau",
    "animaux / pets": r"animal|animaux|pets?\b|chien|chat|zoo",
    "cuisine / magasin": r"cuisine|restaurant|magasin|boutique|vendre|cook|shop|sell",
    "voiture / course": r"voiture|course|conduire|permis|car\b|race|drive",
    "espace / alien": r"espace|alien|plan[eè]te|lune|space|galax",
    "anime / combat": r"anime|manga|combat|ninja|[ée]p[ée]e|sword|battleground",
    "voler (steal)": r"voler|vol\b|steal",
    "+1 / évolution": r"\+1|[ée]volution|evolve",
    "survie / catastrophe": r"survi|catastrophe|tsunami|disaster|escape|[ée]chapp",
    "sport": r"sport|foot|soccer|basket|volley|tennis|golf",
}


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def trouver_theme(objectif: str, themes: dict) -> str | None:
    o = objectif.lower()
    scores = {t: len(re.findall(rx, o)) for t, rx in SYNONYMES.items() if t in themes}
    best = max(scores.items(), key=lambda kv: kv[1], default=(None, 0))
    return best[0] if best[1] else None


def leaders(conn: sqlite3.Connection, theme: str, n: int = 8) -> list[dict]:
    rx = re.compile(THEMES[theme])
    q = """SELECT g.universe_id, g.name, COALESCE(g.description,''), g.created, g.max_players,
                  m.playing_avg, m.like_ratio, m.visits
           FROM games g JOIN metrics m ON m.universe_id = g.universe_id
           WHERE g.created >= date('now', '-18 months') AND m.visits >= 300000 AND m.playing_avg >= 200
           ORDER BY m.playing_avg DESC"""
    out = []
    for u, nom, desc, cree, serveur, moy, lk, vis in conn.execute(q):
        if not rx.search((nom or "").lower()):
            continue
        passes = conn.execute("SELECT name, price FROM passes WHERE universe_id=? AND price>0 ORDER BY price", (u,)).fetchall()
        badges = conn.execute("SELECT name, awarded FROM badges WHERE universe_id=? ORDER BY awarded DESC", (u,)).fetchall()
        out.append({"u": u, "nom": nom, "desc": desc[:600], "cree": (cree or "")[:10], "serveur": serveur,
                    "joueurs": round(moy), "likes": round((lk or 0) * 100), "visites": vis,
                    "passes": passes, "badges": badges[:12]})
        if len(out) >= n:
            break
    return out


def images(ids: list[int]) -> dict[int, list[str]]:
    """URLs des images officielles (API Roblox publique). Vide si pas de réseau."""
    if not ids:
        return {}
    url = ("https://thumbnails.roblox.com/v1/games/multiget/thumbnails?universeIds="
           + ",".join(map(str, ids)) + "&countPerUniverse=3&size=768x432&format=Png")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "TheCollector"}), timeout=20) as r:
            j = json.loads(r.read())
        return {d["universeId"]: [t["imageUrl"] for t in d.get("thumbnails", []) if t.get("imageUrl")] for d in j.get("data", [])}
    except Exception:  # noqa: BLE001
        return {}


def wiki_de(u: int) -> Path | None:
    d = ROOT / "exports" / "wikis"
    if d.exists():
        for p in d.glob(f"{u}-*.md"):
            return p
    return None


def echecs(conn: sqlite3.Connection, theme: str, n: int = 6) -> list[dict]:
    """Jeux du thème qui ont eu du monde (>= 300k visites) mais sont tombés sous 60 joueurs."""
    rx = re.compile(THEMES[theme])
    q = """SELECT g.universe_id, g.name, g.created, m.playing_avg, m.like_ratio, m.visits,
                  (SELECT COUNT(*) FROM passes p WHERE p.universe_id=g.universe_id AND p.price>0)
           FROM games g JOIN metrics m ON m.universe_id = g.universe_id
           WHERE g.created >= date('now', '-18 months') AND m.visits >= 300000 AND m.playing_avg < 60
           ORDER BY m.visits DESC"""
    out = []
    for u, nom, cree, moy, lk, vis, np_ in conn.execute(q):
        if rx.search((nom or "").lower()):
            out.append({"u": u, "nom": nom, "cree": (cree or "")[:10], "joueurs": round(moy or 0),
                        "likes": round((lk or 0) * 100), "visites": vis, "passes": np_})
            if len(out) >= n:
                break
    return out


def _n(v) -> str:
    return f"{v or 0:,}".replace(",", " ")


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _da_mesuree(groupe: list[dict]) -> dict:
    """Médianes des mesures en jeu d'un groupe de jeux + palette commune."""
    ms = [x["capt"] for x in groupe if x.get("capt")]
    if not ms:
        return {}
    r = {"jeux": len(ms)}
    for k in ("lumi", "contraste", "satur", "chaud"):
        r[k] = _med([m["monde"][k] for m in ms])
    r["ciel"] = _med([m.get("ciel") for m in ms])
    cotes = {c: _med([m.get("interface_depart", {}).get(c) for m in ms]) for c in ("gauche", "droite", "haut", "bas")}
    r["interface"] = cotes
    r["interface_total"] = _med([m.get("interface_total") for m in ms])
    q = {}
    for m in ms:
        for c in m.get("couleurs", []):
            h = c["hex"].lstrip("#")
            rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
            k = tuple(v >> 5 for v in rgb)
            a = q.setdefault(k, [0, 0, 0, 0.0])
            for i in range(3):
                a[i] += rgb[i] * c["part"]
            a[3] += c["part"]
    top = sorted(q.values(), key=lambda a: -a[3])[:8]
    tot = sum(a[3] for a in top) or 1
    r["palette"] = [{"hex": "#%02x%02x%02x" % tuple(int(a[i] / a[3]) for i in range(3)), "part": round(100 * a[3] / tot)} for a in top if a[3]]
    return r


def _mots_da(d: dict) -> str:
    if not d:
        return ""
    lum = "clair" if d["lumi"] >= 60 else "sombre" if d["lumi"] < 40 else "moyen"
    sat = "très saturé" if d["satur"] >= 50 else "peu saturé" if d["satur"] < 30 else "saturé"
    ch = "chaud" if d["chaud"] >= 40 else "froid" if d["chaud"] < 20 else "neutre"
    cote = max(d["interface"], key=lambda c: d["interface"][c] or 0)
    return f"monde {lum}, {sat}, {ch}, contraste {d['contraste']} ; ciel visible {d['ciel']} % ; interface surtout à {cote}"


def construire(conn: sqlite3.Connection, objectif: str, theme: str | None = None) -> tuple[Path, Path]:
    from . import captures, savoir
    th = json.loads((ROOT / "exports" / "themes.json").read_text(encoding="utf-8"))["themes"]
    me = json.loads((ROOT / "exports" / "mecaniques.json").read_text(encoding="utf-8"))
    theme = theme or trouver_theme(objectif, th)
    if not theme or theme not in th:
        raise SystemExit("Thème introuvable dans l'objectif. Thèmes possibles : " + ", ".join(th))
    v = th[theme]
    L = leaders(conn, theme)
    E = echecs(conn, theme)
    for x in L + E:
        x["capt"], x["imgs"] = captures.derniere(x["u"])
    sans = [x for x in L if not x["imgs"]]
    pages = images([x["u"] for x in sans])  # image de la page du jeu seulement si pas de capture (c'est de la pub)
    daL, daE = _da_mesuree(L), _da_mesuree(E)
    s = slug(theme)
    ico = MACHINE / "ui" / "icones" / "themes" / s
    date = dt.date.today().isoformat()
    sortie = ROOT / "exports" / "topos"
    sortie.mkdir(parents=True, exist_ok=True)
    rel = lambda p: p.relative_to(ROOT).as_posix()  # noqa: E731

    # ---------- Markdown (pour Claude) ----------
    M = [f"# Topo : {theme}", "", f"- Objectif : {objectif}", f"- Calculé le {date} par TheCollector (sans IA)",
         "- Méthode à suivre pour lire ce topo : machine/methode/decorticage.md (grilles A, B, C, D).",
         "- Règle : chaque affirmation dit sa source (base, capture, wiki, doc officielle, ou déduit).", "",
         "## 1. Recette du thème (base, jeux créés depuis 18 mois, >= 300k visites)", "",
         f"{v['jeux']} jeux du thème, {v['taux']} % tiennent (>= 200 joueurs en moyenne). "
         "Colonnes : % chez ceux qui tiennent / % chez ceux qui échouent (< 60).", "",
         "| Mécanique | Tiennent | Échouent | Écart |", "|---|---|---|---|"]
    M += [f"| {m['mecanique']} | {m['tiennent']:.0f} % | {m['echouent']:.0f} % | {m['ecart']:+.0f} |" for m in v["mecaniques"]]
    M += ["", "| Passe | Tiennent | Échouent | Écart |", "|---|---|---|---|"]
    M += [f"| {p['passe']} | {p['tiennent']:.0f} % | {p['echouent']:.0f} % | {p['ecart']:+.0f} |" for p in v["passes"]]
    M += ["", f"Repères des jeux qui tiennent : serveur {v['serveur_median']['tiennent']} joueurs (échouent : {v['serveur_median'].get('echouent')}), "
          f"{v['nb_passes_median']['tiennent']} passes (échouent : {v['nb_passes_median'].get('echouent')}), "
          f"prix médian {v['prix_median']['tiennent']} Robux.", "",
          "## 2. Mécaniques sur tout le marché (ratio à soin égal ; > 1 = aide ; tendance sur 90 jours)", ""]
    for nom, m in sorted(me.get("mecaniques", {}).items(), key=lambda kv: -(kv[1].get("ratio_recent") or 0))[:14]:
        M.append(f"- {nom} : ratio {m['ratio']}, sur les jeux récents {m['ratio_recent']}")
    M += ["", "## 3. Leaders du thème (à décortiquer avec les grilles A, B, C)", ""]
    for x in L:
        top = x["badges"][0][1] if x["badges"] and x["badges"][0][1] else 0
        M += [f"### {x['nom']}", "",
              f"- Chiffres (base) : {x['joueurs']} joueurs en moyenne, {x['likes']} % likes, {_n(x['visites'])} visites, créé {x['cree']}, serveur de {x['serveur']}",
              f"- Description : {x['desc'].replace(chr(10), ' ')[:600]}",
              "- Boutique (base) : " + (", ".join(f"{n} {p} R$" for n, p in x["passes"]) or "aucune passe")]
        if top:
            M.append("- Parcours des joueurs (badges, % de ceux qui ont le 1er) : " + " → ".join(f"{n} {100 * a / top:.0f} %" for n, a in x["badges"] if a))
        else:
            M.append("- Parcours : pas de badges")
        w = wiki_de(x["u"])
        M.append(f"- Wiki : {('exports/wikis/' + w.name) if w else 'pas encore lu'}")
        if x["imgs"]:
            M.append("- Captures EN JEU (à regarder) : " + ", ".join(rel(p) for p in x["imgs"]))
            M.append(f"- Mesures en jeu : {_mots_da(_da_mesuree([x]))}")
            tx = x["capt"].get("textes") or {}
            if x["capt"].get("menu_principal"):
                M.append("- S'ouvre sur un MENU PRINCIPAL (PLAY + modes) avant le jeu")
            for k, lib in (("arrivee", "Texte à l'arrivée"), ("jeu", "Texte en jeu")):
                if tx.get(k):
                    M.append(f"- {lib} (OCR) : " + " | ".join(tx[k])[:500])
        else:
            M.append("- Captures en jeu : aucune (lancer_captures.bat) ; NE PAS juger la DA sur la miniature")
        M += ["- À remplir par Claude : grille A (game design), B (DA), C (interface).", ""]
    M += ["## 4. Jeux du thème qui ont échoué (à comparer)", ""]
    M += [f"- {x['nom']} : {x['joueurs']} joueurs, {x['likes']} % likes, {_n(x['visites'])} visites, {x['passes']} passes"
          + (f", captures : {', '.join(rel(p) for p in x['imgs'])}" if x["imgs"] else "") for x in E] or ["- aucun"]
    M += ["", "## 5. DA mesurée EN JEU (captures, pas les miniatures)", ""]
    if daL:
        M += [f"- Leaders ({daL['jeux']} jeux capturés) : {_mots_da(daL)}",
              f"  luminosité {daL['lumi']}, contraste {daL['contraste']}, saturation {daL['satur']}, part chaude {daL['chaud']} %",
              "  palette du monde : " + " ".join(f"{p['hex']} ({p['part']} %)" for p in daL["palette"])]
        if daE:
            M += [f"- Jeux qui échouent ({daE['jeux']} capturés) : {_mots_da(daE)}",
                  f"  luminosité {daE['lumi']}, contraste {daE['contraste']}, saturation {daE['satur']}, part chaude {daE['chaud']} %"]
    else:
        M.append("- Pas encore de captures en jeu pour ce thème. Lancer : python -m roblox_tracker captures --theme \"" + theme + "\"")
    M += [f"- Icônes recolorées du thème : machine/ui/icones/themes/{s}/ (à ajuster à la palette mesurée)", "",
          "## 6. Documentation officielle Roblox à lire pour chaque étape (data/savoir/)", ""]
    for sujet, (fichiers, _) in savoir.SUJETS.items():
        ok = [f for f in fichiers if (savoir.DOSSIER / f).exists()]
        if ok:
            M.append(f"- {sujet} : " + ", ".join(ok))
    if not any((savoir.DOSSIER / f).exists() for fs, _ in savoir.SUJETS.values() for f in fs):
        M.append("- pas encore téléchargée : python -m roblox_tracker savoir")
    M += ["", "## 7. Ce que Claude doit rendre (détaillé, sourcé)", "",
          "1. Les grilles A, B, C remplies pour au moins 4 leaders, puis la synthèse D (ce que tous font, ce que les échecs font).",
          "2. Le concept : un leader comme modèle + un seul twist, en respectant la recette (section 1).",
          "3. Les 5 premières minutes seconde par seconde (ce qu'on voit, ce qu'on fait, la 1re récompense avant 30 s).",
          "4. Boucle et économie chiffrées (temps cibles → prix), vérifiées avec outils/simu_economie.py.",
          "5. Bible DA tirée des captures : fidélité, palette hex + rôle de chaque couleur, réglages Lighting à copier, "
          "matériaux, formes, style des boutons, police ; 10 prompts de modèles 3D ; 5 prompts d'images de concept.",
          "6. Plan d'interface (quoi, où, quelle taille, quel côté), icônes du thème.",
          "7. Modules du kit (machine/kit) et réglages de Config.lua.", "",
          "## 8. Règles du projet", "",
          "Pas d'emoji dans le nom, textes anglais courts, jouable sur téléphone, 16+ au départ, J+1 >= 8 %, pub = test."]
    md = sortie / f"{date}-{s}.md"
    md.write_text("\n".join(M) + "\n", encoding="utf-8")

    # ---------- HTML (pour toi) ----------
    e = html.escape
    src = lambda p: "../../" + rel(p)  # noqa: E731
    H = [f"<!doctype html><html lang='fr'><meta charset='utf-8'><title>Topo {e(theme)}</title>",
         "<style>body{font-family:system-ui,sans-serif;max-width:1150px;margin:24px auto;padding:0 16px;color:#1b1b1b;background:#fafafa}"
         "h1{margin-bottom:0}.sub{color:#666}.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:16px}"
         ".c{background:#fff;border:1px solid #ddd;border-radius:12px;padding:14px}.c img{width:100%;border-radius:8px}"
         ".shots{display:grid;grid-template-columns:repeat(3,1fr);gap:4px}.shots img{width:100%;border-radius:4px}"
         ".ok{color:#167a2e}.ko{color:#b3261e}.pal span{display:inline-block;width:64px;height:38px;border-radius:6px;margin-right:6px}"
         ".pub{font-size:12px;color:#b3261e}table{border-collapse:collapse}td,th{border-bottom:1px solid #eee;padding:4px 8px;text-align:left}</style>",
         f"<h1>Topo : {e(theme)}</h1><p class='sub'>{e(objectif)} · calculé le {date} par TheCollector, sans IA</p>",
         f"<h2>1. Recette du thème</h2><p>{v['jeux']} jeux, <b>{v['taux']} %</b> tiennent. % chez ceux qui tiennent / chez ceux qui échouent.</p>"
         "<table><tr><th>Mécanique</th><th>Tiennent</th><th>Échouent</th></tr>"]
    for m in v["mecaniques"]:
        cl = "ok" if m["ecart"] >= 5 else "ko" if m["ecart"] <= -5 else ""
        H.append(f"<tr class='{cl}'><td>{e(m['mecanique'])}</td><td>{m['tiennent']:.0f} %</td><td>{m['echouent']:.0f} %</td></tr>")
    H.append("</table><h2>2. DA mesurée en jeu</h2>")
    if daL:
        H.append(f"<p><b>Leaders</b> ({daL['jeux']} capturés) : {e(_mots_da(daL))}</p><p class='pal'>"
                 + "".join(f"<span title='{p['hex']} {p['part']} %' style='background:{p['hex']}'></span>" for p in daL["palette"]) + "</p>")
        if daE:
            H.append(f"<p><b>Jeux qui échouent</b> ({daE['jeux']} capturés) : {e(_mots_da(daE))}</p>")
    else:
        H.append(f"<p class='ko'>Pas encore de captures en jeu pour ce thème : lance <code>lancer_captures.bat</code>. "
                 "Les images de la page d'un jeu sont de la pub, elles ne montrent pas la vraie DA.</p>")
    H.append("<h2>3. Leaders du thème</h2><div class='g'>")
    for x in L:
        if x["imgs"]:
            im = "<div class='shots'>" + "".join(f"<img src='{e(src(p))}' loading='lazy'>" for p in x["imgs"][:3]) + "</div>"
        else:
            u0 = pages.get(x["u"], [])[:1]
            im = "".join(f"<img src='{e(u)}' loading='lazy'><p class='pub'>Image de la page du jeu (pub), pas encore de capture en jeu</p>" for u in u0)
        top = x["badges"][0][1] if x["badges"] and x["badges"][0][1] else 0
        par = " → ".join(f"{e(n)} {100 * a / top:.0f} %" for n, a in x["badges"][:6] if a) if top else "pas de badges"
        pas = "".join(f"<tr><td>{e(n)}</td><td>{p} R$</td></tr>" for n, p in x["passes"][:12])
        H.append(f"<div class='c'>{im}<h3>{e(x['nom'])}</h3><p>{x['joueurs']} joueurs · {x['likes']} % likes · créé {x['cree']} · serveur {x['serveur']}</p>"
                 + (f"<p><i>{e(_mots_da(_da_mesuree([x])))}</i></p>" if x["capt"] else "")
                 + f"<p>{e(x['desc'][:280])}</p><p><b>Parcours</b> : {par}</p><table>{pas}</table></div>")
    H.append("</div><h2>4. Jeux du thème qui ont échoué</h2><ul>")
    H += [f"<li>{e(x['nom'])} : {x['joueurs']} joueurs, {x['likes']} % likes, {x['passes']} passes</li>" for x in E]
    H.append("</ul>")
    if (ico / "planche.png").exists():
        H.append(f"<h2>5. Icônes aux couleurs du thème</h2><img style='width:100%;border-radius:8px' src='../../machine/ui/icones/themes/{s}/planche.png'>")
    H += ["<h2>6. Ensuite</h2><p>Donne le fichier .md du même nom à Claude : « lis ce topo avec la méthode et fais le décorticage complet ». "
          "Il remplit les grilles sur les captures en jeu, puis rend le concept, les 5 premières minutes, l'économie, la bible DA et les prompts.</p></html>"]
    page = sortie / f"{date}-{s}.html"
    page.write_text("\n".join(H), encoding="utf-8")
    return page, md


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m roblox_tracker topo")
    p.add_argument("objectif", nargs="*", help="l'objectif en quelques mots (ex. jeu 16+ ragdoll mobile)")
    p.add_argument("--theme", help="forcer un thème (voir exports/themes.json)")
    p.add_argument("--db", default=str(ROOT / "data" / "roblox.db"))
    a = p.parse_args(argv)
    import os
    conn = sqlite3.connect(os.environ.get("ROBLOX_TRACKER_DB", a.db))
    page, md = construire(conn, " ".join(a.objectif) or (a.theme or ""), a.theme)
    print(f"Topo prêt : {page}\nVersion pour Claude : {md}")
    try:
        import webbrowser
        webbrowser.open(page.as_uri())
    except Exception:  # noqa: BLE001
        pass
    return 0
