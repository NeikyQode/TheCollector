"""Recette par thème : ce que font les jeux qui TIENNENT d'un thème, et pas ceux qui échouent.

Pour chaque thème (mots-clés du titre), jeux créés depuis 18 mois avec >= 300 000 visites :
  - tiennent = >= 200 joueurs simultanés moyens ; échouent = < 60.
  - pour chaque mécanique et chaque type de passe : part chez ceux qui tiennent vs ceux qui échouent ;
  - taille de serveur, nombre de passes, prix médian, longueur de description, chez les deux groupes ;
  - les 5 leaders du thème (à lire en détail).
Sortie : exports/themes.json. Recalcul automatique après chaque cycle (appelé par mecaniques.mettre_a_jour).
Les thèmes se règlent dans THEMES ci-dessous.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics as st
from pathlib import Path

from .mecaniques import MECANIQUES, PASSES, VISITES_MIN, MOIS, _charger_brut

THEMES: dict[str, str] = {
    "ragdoll / physique": r"ragdoll|physics|crash",
    "jardin / ferme": r"garden|farm|grow a|plant|seed",
    "entraînement / muscle / boxe": r"train|strength|muscle|\bgym\b|\blift|punch|boxing",
    "ville / prison / crime": r"\bcity\b|town|prison|police|crime|heist",
    "pêche / océan": r"fish|ocean|\bsea\b|shark|boat",
    "animaux / pets": r"\bpets?\b|animal|\bdog\b|\bcat\b|\bzoo\b",
    "cuisine / magasin": r"cook|restaurant|pizza|burger|\bcafe|\bshop\b|store|\bsell\b",
    "voiture / course": r"\bcars?\b|drive|driving|\brace|racing|truck",
    "espace / alien": r"space|alien|planet|\bmoon\b|galaxy",
    "anime / combat": r"anime|battleground|ninja|sword|slayer",
    "voler (steal)": r"\bsteal",
    "+1 / évolution": r"\+ ?1\b|evolution|evolve",
    "survie / catastrophe": r"surviv|disaster|tsunami|flood|escape",
    "sport": r"soccer|football|basket|volley|tennis|golf|hockey",
}
ECHEC = 60


def _part(groupe, test) -> float:
    return round(100 * sum(1 for j in groupe if test(j)) / len(groupe), 1) if groupe else 0.0


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 1) if xs else None


def calculer(conn) -> dict:
    jeux = _charger_brut(conn)
    res = {"calcule_le": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "themes": {}}
    for theme, rx in THEMES.items():
        r = re.compile(rx)
        T = [j for j in jeux if r.search(j["nom"].lower())]
        H = [j for j in T if j["moy"] >= 200]
        C = [j for j in T if j["moy"] < ECHEC]
        if len(H) < 5 or len(C) < 5:
            continue
        mec = []
        for nom, mrx in MECANIQUES.items():
            m = re.compile(mrx)
            ph, pc = _part(H, lambda j: m.search(j["texte"])), _part(C, lambda j: m.search(j["texte"]))
            mec.append({"mecanique": nom, "tiennent": ph, "echouent": pc, "ecart": round(ph - pc, 1)})
        pas = []
        for nom, prx in PASSES.items():
            p = re.compile(prx)
            t = lambda j: any(pr and p.search(n) for n, pr in j["passes"])
            ph, pc = _part(H, t), _part(C, t)
            pas.append({"passe": nom, "tiennent": ph, "echouent": pc, "ecart": round(ph - pc, 1)})
        prix = lambda g: [_med([pr for _, pr in j["passes"] if pr]) for j in g]
        res["themes"][theme] = {
            "jeux": len(T), "tiennent": len(H), "echouent": len(C),
            "taux": round(100 * len(H) / len(T), 1),
            "mecaniques": sorted(mec, key=lambda x: -x["ecart"]),
            "passes": sorted(pas, key=lambda x: -x["ecart"]),
            "serveur_median": {"tiennent": _med([j["serveur"] for j in H]), "echouent": _med([j["serveur"] for j in C])},
            "nb_passes_median": {"tiennent": _med([len(j["passes"]) for j in H]), "echouent": _med([len(j["passes"]) for j in C])},
            "prix_median": {"tiennent": _med(prix(H)), "echouent": _med(prix(C))},
            "description_median": {"tiennent": _med([j["desc_len"] for j in H]), "echouent": _med([j["desc_len"] for j in C])},
            "leaders": [{"nom": j["nom"][:60], "joueurs": round(j["moy"]), "u": j["u"]}
                        for j in sorted(T, key=lambda j: -j["moy"])[:5]],
        }
    return res


def en_markdown(res: dict) -> str:
    """Version lisible : une recette par thème (ce qui distingue les jeux qui tiennent)."""
    L = ["# Recettes par thème", "",
         f"Calculé le {res.get('calcule_le')} par TheCollector, sans IA, sur les jeux créés depuis 18 mois "
         f"avec au moins 300 000 visites. « Tiennent » = 200 joueurs ou plus en moyenne, « échouent » = moins de 60.",
         "Lire « 55 % / 29 % » ainsi : 55 % des jeux qui tiennent ont la mécanique, contre 29 % de ceux qui échouent. "
         "C'est une corrélation, pas une preuve.", ""]
    for theme, v in sorted(res.get("themes", {}).items(), key=lambda kv: -kv[1]["taux"]):
        L += [f"## {theme}", "",
              f"{v['jeux']} jeux, {v['taux']} % tiennent. Leaders : "
              + ", ".join(f"{l['nom']} ({l['joueurs']})" for l in v["leaders"][:3]) + ".", ""]
        plus = [m for m in v["mecaniques"] if m["ecart"] >= 5][:5]
        moins = [m for m in v["mecaniques"] if m["ecart"] <= -5][-3:]
        pplus = [p for p in v["passes"] if p["ecart"] >= 5][:3]
        if plus:
            L.append("- **À mettre** : " + ", ".join(f"{m['mecanique']} ({m['tiennent']:.0f} % / {m['echouent']:.0f} %)" for m in plus))
        if moins:
            L.append("- **À éviter** : " + ", ".join(f"{m['mecanique']} ({m['tiennent']:.0f} % / {m['echouent']:.0f} %)" for m in moins))
        if pplus:
            L.append("- **Passes qui comptent** : " + ", ".join(f"{p['passe']} ({p['tiennent']:.0f} % / {p['echouent']:.0f} %)" for p in pplus))
        sv, np_, px = v["serveur_median"], v["nb_passes_median"], v["prix_median"]
        L.append(f"- **Repères** : serveur de {sv['tiennent']} joueurs (contre {sv['echouent']}), {np_['tiennent']} passes "
                 f"(contre {np_['echouent']}), prix médian {px['tiennent']} Robux (contre {px['echouent']})")
        L.append("")
    return "\n".join(L)


def mettre_a_jour(conn, root: Path) -> dict:
    res = calculer(conn)
    for nom, contenu in (("themes.json", json.dumps(res, ensure_ascii=False, indent=1)),
                         ("recettes_themes.md", en_markdown(res))):
        sortie = root / "exports" / nom
        tmp = sortie.with_suffix(".tmp")
        tmp.write_text(contenu, encoding="utf-8")
        tmp.replace(sortie)
    return res
