"""Wikis de joueurs : récupère le maximum d'infos de conception sur les jeux, sans IA (0 token).

Pour chaque jeu à étudier (5 leaders de chaque thème + les plus gros jeux récents + wikis_manuels.txt) :
  1. trouve son wiki : essaie <nom>.fandom.com et <nom>.wiki.gg (API MediaWiki publique) ;
  2. liste les pages du wiki et télécharge le texte et les TABLEAUX de chaque page
     (objets, prix, raretés, gains, coûts de renaissance... : c'est là qu'est l'économie du jeu) ;
  3. télécharge les images d'interface (noms contenant UI, GUI, Shop, Menu, HUD, Screenshot...) ;
  4. écrit une fiche lisible par jeu : exports/wikis/<id>-<nom>.md (pages, tableaux, images).
Les sites qui ne sont pas des wikis MediaWiki (sites de guides) s'ajoutent à la main dans
wikis_manuels.txt : une ligne « universeId URL » ; la page et les liens du même site (1 niveau) sont lus.

Ne tourne que sur Windows (les sites sont bloqués depuis le cloud). Lent exprès : 1 requête par seconde.
Commande : python -m roblox_tracker wikis [--jeux 100] [--pages 300] [--images 40]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "wikis.db"
OUT = ROOT / "exports" / "wikis"
IMG = ROOT / "data" / "wikis_images"
UA = "TheCollector/1.0 (recherche personnelle sur le game design Roblox)"
PAUSE = 1.0
MOTS_UI = re.compile(r"\b(ui|gui|hud|shop|store|menu|screen|screenshot|interface|inventory|index|button|"
                     r"rebirth|upgrade|gamepass|pass|map|lobby|leaderboard|codes?|settings|daily|gift)\b", re.I)

_dernier = 0.0


def _get(url: str, timeout: int = 25) -> bytes | None:
    global _dernier
    attente = PAUSE - (time.monotonic() - _dernier)
    if attente > 0:
        time.sleep(attente)
    _dernier = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410, 403):
                return None
            time.sleep(3 * (essai + 1))
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(3 * (essai + 1))
    return None


def _json(url: str) -> dict | None:
    b = _get(url)
    if not b:
        return None
    try:
        return json.loads(b.decode("utf-8", "replace"))
    except ValueError:
        return None


# ---------- noms de jeux -> noms de wikis possibles ----------

def nom_propre(nom: str) -> str:
    n = re.sub(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】", " ", nom)
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode()
    n = re.sub(r"\b(upd(ate)?|new|beta|alpha|release|event|x2|2x|w\d+|s\d+)\b", " ", n, flags=re.I)
    n = re.sub(r"[^A-Za-z0-9+ ]", " ", n).replace("+", " ")
    return re.sub(r"\s+", " ", n).strip().lower()


def candidats(nom: str) -> list[str]:
    n = nom_propre(nom)
    if not n:
        return []
    mots = n.split()
    vus, out = set(), []
    for s in ("-".join(mots), "".join(mots), "-".join(w for w in mots if w not in ("a", "an", "the")),
              "".join(w for w in mots if w not in ("a", "an", "the")), "-".join(mots) + "-roblox"):
        if s and s not in vus:
            vus.add(s)
            out.append(s)
    return out


def trouver_wiki(nom: str) -> str | None:
    """Renvoie l'URL de l'API MediaWiki du wiki du jeu, ou None."""
    cible = set(nom_propre(nom).split()) - {"a", "an", "the", "roblox"}
    for s in candidats(nom):
        for base in (f"https://{s}.fandom.com", f"https://{s}.wiki.gg"):
            api = base + "/api.php"
            j = _json(api + "?action=query&meta=siteinfo&format=json")
            if not j or "query" not in j:
                continue
            titre = set(nom_propre(j["query"]["general"].get("sitename", "")).split()) - {"wiki", "roblox"}
            if cible and len(cible & titre) >= max(1, len(cible) // 2):
                return api
    return None


# ---------- lecture des pages ----------

class _Texte(HTMLParser):
    """HTML -> texte + tableaux (liste de lignes, cellules en texte)."""

    def __init__(self):
        super().__init__()
        self.texte, self.tableaux = [], []
        self._pile_tab, self._ligne, self._cellule = [], None, None
        self._ignore = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._ignore += 1
        elif tag == "table":
            self._pile_tab.append([])
        elif tag == "tr" and self._pile_tab:
            self._ligne = []
        elif tag in ("td", "th") and self._ligne is not None:
            self._cellule = []
        elif tag in ("br", "p", "li", "h2", "h3", "h4"):
            self.texte.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._ignore = max(0, self._ignore - 1)
        elif tag in ("td", "th") and self._cellule is not None and self._ligne is not None:
            self._ligne.append(re.sub(r"\s+", " ", "".join(self._cellule)).strip())
            self._cellule = None
        elif tag == "tr" and self._ligne is not None and self._pile_tab:
            if any(self._ligne):
                self._pile_tab[-1].append(self._ligne)
            self._ligne = None
        elif tag == "table" and self._pile_tab:
            t = self._pile_tab.pop()
            if len(t) >= 2:
                self.tableaux.append(t)

    def handle_data(self, data):
        if self._ignore:
            return
        if self._cellule is not None:
            self._cellule.append(data)
        else:
            self.texte.append(data)


def html_vers_texte(h: str) -> tuple[str, list]:
    p = _Texte()
    p.feed(h)
    t = re.sub(r"\n\s*\n+", "\n\n", html.unescape("".join(p.texte)))
    return t.strip(), p.tableaux


def lire_wiki(api: str, max_pages: int) -> tuple[list[dict], list[str]]:
    pages, titres, cont = [], [], ""
    while len(titres) < max_pages:
        j = _json(api + "?action=query&list=allpages&aplimit=500&apnamespace=0&format=json" + cont)
        if not j:
            break
        titres += [p["title"] for p in j.get("query", {}).get("allpages", [])]
        if "continue" not in j:
            break
        cont = "&apcontinue=" + urllib.parse.quote(j["continue"]["apcontinue"])
    images = set()
    for t in titres[:max_pages]:
        j = _json(api + "?action=parse&prop=text|images&redirects=1&format=json&page=" + urllib.parse.quote(t))
        if not j or "parse" not in j:
            continue
        texte, tableaux = html_vers_texte(j["parse"]["text"]["*"])
        pages.append({"titre": t, "texte": texte[:20000], "tableaux": tableaux[:30]})
        images.update(j["parse"].get("images", []))
    return pages, sorted(images)


def urls_images(api: str, noms: list[str], limite: int) -> list[tuple[str, str]]:
    choisies = [n for n in noms if MOTS_UI.search(n.replace("_", " "))][:limite]
    out = []
    for i in range(0, len(choisies), 40):
        lot = "|".join("File:" + n for n in choisies[i:i + 40])
        j = _json(api + "?action=query&prop=imageinfo&iiprop=url&format=json&titles=" + urllib.parse.quote(lot))
        for p in (j or {}).get("query", {}).get("pages", {}).values():
            for ii in p.get("imageinfo", []):
                out.append((p["title"].replace("File:", ""), ii["url"]))
    return out


# ---------- sites de guides (ajoutés à la main) ----------

def lire_site(url: str, max_pages: int = 30) -> list[dict]:
    dom = urllib.parse.urlparse(url).netloc
    a_lire, vus, pages = [url], set(), []
    while a_lire and len(pages) < max_pages:
        u = a_lire.pop(0)
        if u in vus:
            continue
        vus.add(u)
        b = _get(u)
        if not b:
            continue
        h = b.decode("utf-8", "replace")
        texte, tableaux = html_vers_texte(h)
        titre = re.search(r"<title>(.*?)</title>", h, re.S | re.I)
        pages.append({"titre": html.unescape(titre.group(1).strip()) if titre else u, "url": u,
                      "texte": texte[:20000], "tableaux": tableaux[:30]})
        if u == url:  # un seul niveau de liens, même site
            for lien in re.findall(r'href="([^"#]+)"', h):
                v = urllib.parse.urljoin(u, lien)
                if urllib.parse.urlparse(v).netloc == dom and v not in vus and not re.search(r"\.(png|jpg|css|js|svg)$", v):
                    a_lire.append(v)
    return pages


# ---------- base, sorties ----------

def connecter() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS wikis (universe_id INTEGER PRIMARY KEY, nom TEXT, source TEXT, url TEXT,
                                      lu_le TEXT, n_pages INTEGER, n_images INTEGER);
    CREATE TABLE IF NOT EXISTS pages (universe_id INTEGER, titre TEXT, texte TEXT, tableaux TEXT,
                                      PRIMARY KEY (universe_id, titre));
    """)
    return c


def jeux_a_etudier(nb: int) -> list[tuple[int, str]]:
    jeux: dict[int, str] = {}
    th = ROOT / "exports" / "themes.json"
    if th.exists():
        for v in json.loads(th.read_text(encoding="utf-8")).get("themes", {}).values():
            for l in v.get("leaders", []):
                jeux[int(l["u"])] = l["nom"]
    src = ROOT / "data" / "roblox.db"
    if src.exists() and nb > 0:
        c = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        q = """SELECT g.universe_id, g.name FROM games g JOIN metrics m ON m.universe_id = g.universe_id
               WHERE g.created >= date('now', '-6 months') ORDER BY m.playing_avg DESC LIMIT ?"""
        for u, n in c.execute(q, (nb,)):
            jeux.setdefault(int(u), n)
    return list(jeux.items())


def manuels() -> list[tuple[int, str]]:
    f = ROOT / "wikis_manuels.txt"
    if not f.exists():
        f.write_text("# Une ligne par site : universeId URL   (ex. 10775182046 https://throwaseed.com/)\n", encoding="utf-8")
        return []
    out = []
    for ligne in f.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*(\d+)\s+(https?://\S+)", ligne)
        if m:
            out.append((int(m.group(1)), m.group(2)))
    return out


def ecrire_fiche(c: sqlite3.Connection, u: int, nom: str, images: list[str]) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    w = c.execute("SELECT source, url, lu_le FROM wikis WHERE universe_id=?", (u,)).fetchone()
    L = [f"# Wiki : {nom}", "", f"- Source : {w[0]} {w[1]} (lu le {w[2]})" if w else "", ""]
    for titre, texte, tabs in c.execute("SELECT titre, texte, tableaux FROM pages WHERE universe_id=? ORDER BY titre", (u,)):
        tabs = json.loads(tabs or "[]")
        L += [f"## {titre}", "", (texte or "")[:1500].strip(), ""]
        for t in tabs[:5]:
            larg = max(len(r) for r in t)
            L.append("| " + " | ".join((t[0] + [""] * larg)[:larg]) + " |")
            L.append("|" + "---|" * larg)
            for r in t[1:40]:
                L.append("| " + " | ".join(x.replace("|", "/") for x in (r + [""] * larg)[:larg]) + " |")
            L.append("")
    if images:
        L += ["## Images d'interface téléchargées", ""] + [f"- {i}" for i in images]
    slug = "-".join(nom_propre(nom).split())[:40] or "jeu"
    p = OUT / f"{u}-{slug}.md"
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return p


def lancer(nb_jeux: int = 100, max_pages: int = 300, max_images: int = 40, refaire_jours: int = 14) -> None:
    c = connecter()
    print(f"Wikis : {len(jeux_a_etudier(nb_jeux))} jeux à étudier + sites manuels")
    deja = {u: lu for u, lu in c.execute("SELECT universe_id, lu_le FROM wikis")}
    limite = time.strftime("%Y-%m-%d", time.gmtime(time.time() - refaire_jours * 86400))
    for u, nom in jeux_a_etudier(nb_jeux):
        if u in deja and (deja[u] or "") >= limite:
            continue
        api = trouver_wiki(nom)
        if not api:
            c.execute("INSERT OR REPLACE INTO wikis VALUES (?,?,?,?,?,?,?)", (u, nom, "aucun", None, time.strftime("%Y-%m-%d"), 0, 0))
            c.commit()
            print(f"  - {nom[:50]} : pas de wiki trouvé")
            continue
        print(f"  + {nom[:50]} : {api}")
        pages, imgs = lire_wiki(api, max_pages)
        c.execute("DELETE FROM pages WHERE universe_id=?", (u,))
        c.executemany("INSERT OR REPLACE INTO pages VALUES (?,?,?,?)",
                      [(u, p["titre"], p["texte"], json.dumps(p["tableaux"], ensure_ascii=False)) for p in pages])
        dossier = IMG / str(u)
        dossier.mkdir(parents=True, exist_ok=True)
        gardees = []
        for nom_img, url in urls_images(api, imgs, max_images):
            b = _get(url)
            if b:
                f = dossier / re.sub(r"[^A-Za-z0-9._-]", "_", nom_img)[:100]
                f.write_bytes(b)
                gardees.append(f.name)
        c.execute("INSERT OR REPLACE INTO wikis VALUES (?,?,?,?,?,?,?)",
                  (u, nom, "mediawiki", api.replace("/api.php", ""), time.strftime("%Y-%m-%d"), len(pages), len(gardees)))
        c.commit()
        print(f"    {len(pages)} pages, {len(gardees)} images -> {ecrire_fiche(c, u, nom, gardees).name}")
    for u, url in manuels():
        pages = lire_site(url)
        c.executemany("INSERT OR REPLACE INTO pages VALUES (?,?,?,?)",
                      [(u, p["titre"], p["texte"], json.dumps(p["tableaux"], ensure_ascii=False)) for p in pages])
        c.execute("INSERT OR REPLACE INTO wikis VALUES (?,?,?,?,?,?,?)", (u, url, "site", url, time.strftime("%Y-%m-%d"), len(pages), 0))
        c.commit()
        print(f"  + site manuel {url} : {len(pages)} pages -> {ecrire_fiche(c, u, url, []).name}")
    n = c.execute("SELECT COUNT(*), SUM(source='mediawiki') FROM wikis").fetchone()
    print(f"Terminé : {n[1] or 0} wikis trouvés sur {n[0]} jeux. Fiches dans {OUT}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m roblox_tracker wikis")
    p.add_argument("--jeux", type=int, default=100, help="nombre de gros jeux récents en plus des leaders de thème")
    p.add_argument("--pages", type=int, default=300, help="pages max par wiki")
    p.add_argument("--images", type=int, default=40, help="images d'interface max par wiki")
    a = p.parse_args(argv)
    lancer(a.jeux, a.pages, a.images)
    return 0
