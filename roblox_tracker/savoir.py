"""Savoir officiel Roblox : la documentation créateur (game design, interface, DA, économie,
monétisation, analytics), téléchargée depuis sa source publique sur GitHub
(github.com/Roblox/creator-docs, licence CC BY 4.0) et relue toute seule tous les 7 jours.

Le topo y pioche les règles qui concernent l'étape en cours (premières minutes, boutique,
interface, lumière…), avec le fichier d'origine pour vérifier.

  python -m roblox_tracker savoir            télécharge / met à jour (≈150 pages, 2 Mo)
  python -m roblox_tracker savoir onboarding  affiche les règles d'un sujet
"""
from __future__ import annotations

import datetime as dt
import json
import posixpath
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOSSIER = ROOT / "data" / "savoir"
B = "https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/"
DEPARTS = ["production/game-design/index.md", "production/analytics/index.md", "production/monetization/index.md",
           "production/promotion/index.md", "art/index.md", "ui/index.md", "environment/lighting.md",
           "tutorials/curriculums/environmental-art/index.md", "tutorials/curriculums/user-interface-design/index.md",
           "production/game-design/ui-ux-design.md", "production/game-design/core-loops.md",
           "production/game-design/onboarding-techniques.md"]
PERMIS = ("production/", "art/", "tutorials/curriculums/environmental-art", "tutorials/curriculums/user-interface-design",
          "environment/", "ui/", "effects/")
RELIRE_JOURS = 7

# sujet -> (fichiers prioritaires, mots-clés)
SUJETS = {
    "onboarding": (["production__game-design__onboarding.md", "production__game-design__onboarding-techniques.md",
                    "production__game-design__design-for-roblox.md"], r"FTUE|onboard|tutorial|first"),
    "boucle": (["production__game-design__core-loops.md", "production__game-design__introduction-to-quest-design.md"], r"loop|quest|progress"),
    "economie": (["production__game-design__balance-virtual-economies.md", "production__analytics__economy-events.md"], r"sink|source|currency|economy"),
    "monetisation": (["production__game-design__monetization-foundations.md", "production__game-design__contextual-purchases.md",
                      "production__monetization__passes.md", "production__monetization__developer-products.md",
                      "production__monetization__price-optimization.md"], r"price|purchase|shop|pass|product"),
    "interface": (["production__game-design__ui-ux-design.md", "tutorials__curriculums__user-interface-design__choose-an-art-style.md",
                   "tutorials__curriculums__user-interface-design__wireframe-your-layouts.md"], r"button|icon|HUD|color|font|layout"),
    "da": (["tutorials__curriculums__environmental-art__index.md", "tutorials__curriculums__environmental-art__greybox-your-environment.md",
            "tutorials__curriculums__environmental-art__develop-polished-assets.md", "environment__lighting.md"], r"light|color|material|style|silhouette"),
    "retention": (["production__analytics__retention.md", "production__game-design__liveops-essentials.md",
                   "production__game-design__content-updates.md"], r"retention|D1|D7|update|event"),
}


def _get(p: str) -> str | None:
    try:
        req = urllib.request.Request(B + p, headers={"User-Agent": "TheCollector/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None


def a_jour() -> bool:
    f = DOSSIER / "_index.json"
    if not f.exists():
        return False
    d = json.loads(f.read_text(encoding="utf-8")).get("date", "2000-01-01")
    return (dt.date.today() - dt.date.fromisoformat(d)).days < RELIRE_JOURS


def telecharger(max_pages: int = 400) -> int:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    vus, todo, n = set(), list(DEPARTS), 0
    while todo and n < max_pages:
        p = todo.pop(0)
        if p in vus:
            continue
        vus.add(p)
        t = _get(p)
        if t is None and not p.endswith("index.md"):
            alt = p[:-3] + "/index.md"
            vus.add(alt)
            t = _get(alt)
            p = alt if t else p
        if not t:
            continue
        n += 1
        (DOSSIER / p.replace("/", "__")).write_text(t, encoding="utf-8")
        for lien in re.findall(r"\]\(([^)\s#]+)", t):
            if lien.startswith("http"):
                m = re.match(r"https://create\.roblox\.com/docs/(?:en-us/)?(.+)", lien)
                if not m:
                    continue
                lien = "/" + m.group(1)
            q = lien.lstrip("/") if lien.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(p), lien))
            q = re.sub(r"^(docs/)?(en-us/)?", "", q)
            if not q.endswith(".md"):
                q = q.rstrip("/") + ".md"
            if q.startswith(PERMIS) and q not in vus:
                todo.append(q)
        time.sleep(0.2)
    (DOSSIER / "_index.json").write_text(json.dumps({"date": dt.date.today().isoformat(), "pages": n}), encoding="utf-8")
    return n


def _propre(l: str) -> str:
    l = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", l)
    return re.sub(r"[*_`]", "", l).strip()


def regles(sujet: str, max_lignes: int = 14) -> list[tuple[str, str]]:
    """Phrases-règles d'un sujet : (texte, fichier source). Puces et phrases avec should/avoid/keep/…"""
    if sujet not in SUJETS or not DOSSIER.exists():
        return []
    fichiers, rx = SUJETS[sujet]
    out, vus = [], set()
    cle = re.compile(r"\b(should|avoid|keep|make sure|ensure|always|never|best|most|critical|important|tend to)\b", re.I)
    for f in fichiers:
        p = DOSSIER / f
        if not p.exists():
            continue
        titre = ""
        for l in p.read_text(encoding="utf-8").splitlines():
            if l.startswith("#"):
                titre = _propre(l.lstrip("#"))
                continue
            if l.lstrip().startswith("<") or len(l) < 40:
                continue
            for phrase in re.split(r"(?<=[.!?])\s+", _propre(l.lstrip("- "))):
                if cle.search(phrase) and 50 < len(phrase) < 260 and phrase not in vus:
                    vus.add(phrase)
                    out.append((f"{titre} : {phrase}" if titre else phrase, f))
                    break
            if len(out) >= max_lignes:
                return out
    return out


def main(argv: list[str] | None = None) -> int:
    argv = argv or []
    if argv and argv[0] != "--force":
        for t, f in regles(argv[0], 30):
            print(f"- {t}  [{f}]")
        return 0
    if not argv and a_jour():
        print("Documentation déjà à jour (moins de 7 jours).")
        return 0
    print(f"{telecharger()} pages de documentation Roblox enregistrées dans {DOSSIER}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
