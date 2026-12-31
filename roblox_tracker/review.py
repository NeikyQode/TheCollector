"""Note de CONCEPTION 0-100 par jeu (DA, concept, accroche, rétention, monétisation, finition).

Flux :
1. `review-export -n 50` : choisit des jeux non notés, télécharge icône + miniatures et écrit une fiche
   SANS les métriques de succès (joueurs, visites, likes) pour ne pas biaiser la note.
2. Quelqu'un (toi, ou Claude Code sur ce PC) regarde les images, applique reviews/GRILLE.md et écrit
   reviews/lot_XXX/notes.json.
3. `review-import reviews/lot_XXX/notes.json` : importe les notes ; design_score est recalculé ici.
"""
from __future__ import annotations

import json
import random
import re
import sqlite3
from pathlib import Path

from .collector import now_iso

# Pondération de la note globale (total 100)
WEIGHTS = {
    "art_direction": 25,
    "concept_clarity": 20,
    "hook": 15,
    "retention_design": 20,
    "monetization_design": 10,
    "polish": 10,
}
CRITERIA_LABELS = {
    "art_direction": "Direction artistique",
    "concept_clarity": "Clarté du concept",
    "hook": "Accroche (vignette, titre, promesse)",
    "retention_design": "Design de rétention",
    "monetization_design": "Design de monétisation",
    "polish": "Finition",
}

# Boucles de rétention à repérer (clé -> libellé)
HOOKS = {
    "progression": "Progression (niveaux, zones, stats)",
    "collection": "Collection (pets, unités, objets à compléter)",
    "rebirth": "Rebirth / prestige",
    "daily_quests": "Quêtes quotidiennes / missions",
    "login_rewards": "Récompenses de connexion",
    "limited_events": "Événements limités / saisons",
    "leaderboards": "Classements",
    "social_coop": "Social / coop",
    "trading": "Échanges entre joueurs",
    "gacha_rng": "Gacha / RNG (œufs, tirages, raretés)",
    "building": "Construction / personnalisation",
}

VISUAL_STYLES = ["low-poly", "cartoon", "anime", "réaliste", "stylisé", "pixel / voxel", "classique Roblox", "horreur sombre", "autre"]
AUDIENCES = ["enfants (<9)", "jeunes (9-12)", "ados (13-17)", "tous publics", "17+"]

TEXT_FIELDS = ("target_age", "target_audience", "visual_style", "core_loop", "strengths", "weaknesses", "notes")

GRILLE = """# Grille de notation : note de CONCEPTION (0-100)

Cette note juge **la conception visible** d'un jeu (ce que montrent l'icône, les miniatures, le titre,
la description, les game passes et les badges), **pas son succès**. Les fiches ne contiennent volontairement
ni joueurs, ni visites, ni likes : ne va pas les chercher, et ne note pas un jeu plus haut parce que tu le connais.

**Note globale** = moyenne pondérée : DA 25 % · concept 20 % · accroche 15 % · rétention 20 % · monétisation 10 % · finition 10 %.

**Utilise toute l'échelle.** Un jeu « correct sans plus » vaut 40-55. 80+ est réservé à ce qui égale les
meilleurs jeux de la plateforme. Moins de 20 = absent / cassé / placeholder. Sois cohérent d'un lot à l'autre :
relis 2-3 notes précédentes avant de commencer un lot.

## 1. Direction artistique (art_direction, 25 %)
Cohérence et identité visuelle : palette, éclairage, style assumé, lisibilité, qualité des modèles et des UI.
- **20** : assets gratuits mélangés, aucune palette, éclairage par défaut, captures vides ou floues.
- **50** : style identifiable mais générique (le « simulator » standard), quelques incohérences, UI correcte.
- **80** : identité forte et reconnaissable, palette maîtrisée, éclairage travaillé, UI sur mesure et cohérente.

## 2. Clarté du concept (concept_clarity, 20 %)
Comprend-on en 3 secondes ce qu'on fait dans ce jeu et pourquoi c'est amusant ?
- **20** : impossible de deviner le gameplay ; titre et images sans rapport.
- **50** : genre compréhensible, mais promesse floue ou identique à 1 000 autres jeux.
- **80** : fantasme clair et original (« deviens X », « survis à Y »), lisible dès l'icône et la 1re miniature.

## 3. Accroche (hook, 15 %)
Icône + titre + 1re miniature donnent-ils envie de cliquer ? (contraste, personnage/émotion, lisibilité en petit,
titre court et cherchable, promesse ou nouveauté visible : UPDATE, événement…)
- **20** : icône illisible ou par défaut, titre générique ou bourré de mots-clés.
- **50** : propre mais banale ; ne se démarque pas dans une grille de jeux.
- **80** : icône qui saute aux yeux en 150 px, émotion/action, titre mémorable, accroche nette.

## 4. Design de rétention (retention_design, 20 %)
Quelles raisons de revenir sont visibles ? Compte les boucles (liste ci-dessous) **et** leur cohérence.
Indices : badges de progression (entonnoir), passes « 2x », mentions dans la description (codes, MAJ hebdo,
événements), UI de quêtes/récompenses sur les captures.
- **20** : aucune boucle visible, jeu « une partie et c'est fini ».
- **50** : 1-2 boucles classiques (progression + collection) sans profondeur visible.
- **80** : plusieurs boucles imbriquées (progression + collection + événements + social), calendrier de contenu visible.

## 5. Design de monétisation (monetization_design, 10 %)
Les passes sont-ils pensés (et non juste « nombreux ») ? Gamme de prix (petit achat d'impulsion → offre premium),
bénéfices clairs, cohérents avec la boucle, sans « pay-to-win » qui casse le jeu.
- **20** : aucun pass, ou passes incompréhensibles / prix aberrants.
- **50** : quelques passes standards (VIP, 2x) sans échelle de prix réfléchie.
- **80** : gamme complète et lisible (≈ 25-100 / 200-500 / 1 000+ R$), bénéfices liés à la boucle principale.

## 6. Finition (polish, 10 %)
Soin général : captures propres, UI sans fautes, description structurée (mises à jour, règles, codes),
miniatures nombreuses et variées, nom et icône à jour.
- **20** : description vide ou copiée, une seule capture, éléments par défaut.
- **50** : correct mais inégal.
- **80** : tout est soigné, cohérent et à jour.

## Boucles de rétention à repérer (retention_hooks)
Écris les clés séparées par des virgules :
""" + "\n".join(f"- `{k}` : {v}" for k, v in HOOKS.items()) + """

## Champs descriptifs
- `visual_style` : un de """ + ", ".join(f"`{s}`" for s in VISUAL_STYLES) + """
- `target_audience` : un de """ + ", ".join(f"`{s}`" for s in AUDIENCES) + """
- `target_age` : fourchette estimée (ex. `9-13`)
- `core_loop` : la boucle principale en une phrase (ex. « tuer des mobs → loot → monter de niveau → nouvelle zone »)
- `strengths` / `weaknesses` : 1-2 phrases chacun, concrets (ce qu'un créateur devrait copier / éviter)
- `notes` : facultatif

## Format de notes.json
Une liste d'objets (un par jeu) :

```json
[
  {"universe_id": 123, "art_direction": 62, "concept_clarity": 70, "hook": 55, "retention_design": 48,
   "monetization_design": 40, "polish": 50, "target_age": "9-13", "target_audience": "jeunes (9-12)",
   "visual_style": "cartoon", "core_loop": "…", "retention_hooks": "progression,collection,rebirth",
   "strengths": "…", "weaknesses": "…", "notes": ""}
]
```
`design_score` est calculé automatiquement à l'import.
"""


def design_score(r: dict) -> float | None:
    tot = wsum = 0.0
    for k, w in WEIGHTS.items():
        v = r.get(k)
        if v is not None:
            tot += float(v) * w
            wsum += w
    return round(tot / wsum, 1) if wsum >= 50 else None  # au moins la moitié des critères


# ------------------------------------------------------------------ sélection
def _pick_spread(rows: list, k: int, rng: random.Random) -> list:
    """Tirage au hasard en tournant sur les genres (tous les genres représentés)."""
    by_genre: dict[str, list] = {}
    for r in rows:
        by_genre.setdefault(r["genre"], []).append(r)
    for lst in by_genre.values():
        rng.shuffle(lst)
    genres = list(by_genre)
    rng.shuffle(genres)
    out = []
    while len(out) < k and any(by_genre.values()):
        for gname in genres:
            if by_genre[gname] and len(out) < k:
                out.append(by_genre[gname].pop())
    return out


def select_games(conn: sqlite3.Connection, n: int, strategy: str = "mixed", seed: int | None = None) -> list[dict]:
    rng = random.Random(seed)
    rows = [dict(r) for r in conn.execute(
        """SELECT g.universe_id, COALESCE(NULLIF(g.genre_l1,''), NULLIF(g.genre,''), 'Inconnu') AS genre,
                  m.playing, m.visits, m.age_days, m.playing_peak
           FROM games g JOIN metrics m USING(universe_id)
           LEFT JOIN design_reviews d USING(universe_id)
           WHERE d.universe_id IS NULL AND COALESCE(m.visits,0) >= 1""")]
    pools = {
        "random": [r for r in rows if (r["visits"] or 0) >= 1000],
        "success": [r for r in rows if max(r["playing"] or 0, r["playing_peak"] or 0) >= 1000],
        "recent": [r for r in rows if r["age_days"] is not None and r["age_days"] < 180 and (r["visits"] or 0) >= 1000],
    }
    plan = {"mixed": [("random", 0.4), ("success", 0.3), ("recent", 0.3)],
            "random": [("random", 1.0)], "success": [("success", 1.0)], "recent": [("recent", 1.0)]}[strategy]
    chosen: dict[int, dict] = {}
    for i, (pool, share) in enumerate(plan):
        k = n - len(chosen) if i == len(plan) - 1 else round(n * share)
        cand = [r for r in pools[pool] if r["universe_id"] not in chosen]
        for r in _pick_spread(cand, k, rng):
            chosen[r["universe_id"]] = {**r, "pool": pool}
    if len(chosen) < n:  # complète avec n'importe quel jeu ≥ 1 000 visites
        cand = [r for r in pools["random"] if r["universe_id"] not in chosen]
        for r in _pick_spread(cand, n - len(chosen), rng):
            chosen[r["universe_id"]] = {**r, "pool": "random"}
    return list(chosen.values())[:n]


# ------------------------------------------------------------------ export
def _slug(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")
    return s[:40] or "jeu"


def next_lot_dir(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    nums = [int(m.group(1)) for p in root.iterdir() if (m := re.fullmatch(r"lot_(\d+)", p.name))]
    d = root / f"lot_{(max(nums) + 1) if nums else 1:03d}"
    d.mkdir()
    return d


def build_fiche(conn: sqlite3.Connection, uid: int) -> dict:
    """Fiche descriptive SANS métriques de succès (ni joueurs, ni visites, ni likes, ni favoris)."""
    g = conn.execute("SELECT * FROM games WHERE universe_id=?", (uid,)).fetchone()
    passes = conn.execute("SELECT name, price, for_sale FROM passes WHERE universe_id=? ORDER BY price IS NULL, price",
                          (uid,)).fetchall()
    badges = conn.execute("SELECT name, awarded, created FROM badges WHERE universe_id=? ORDER BY awarded DESC",
                          (uid,)).fetchall()
    top = badges[0]["awarded"] if badges and badges[0]["awarded"] else None
    e = conn.execute("SELECT n_media, n_videos, enriched_at FROM enrich WHERE universe_id=?", (uid,)).fetchone()
    return {
        "universe_id": uid,
        "nom": g["name"],
        "genre": g["genre_l1"] or g["genre"],
        "sous_genre": g["genre_l2"],
        "type_createur": g["creator_type"],
        "joueurs_max_par_serveur": g["max_players"],
        "cree_le": (g["created"] or "")[:10],
        "mis_a_jour_le": (g["updated"] or "")[:10],
        "description": g["description"],
        "game_passes": [{"nom": p["name"], "prix": p["price"], "en_vente": bool(p["for_sale"])} for p in passes],
        "badges": [{"nom": b["name"],
                    "pct_des_joueurs_du_badge_le_plus_obtenu": round(100 * (b["awarded"] or 0) / top, 2) if top else None,
                    "cree_le": (b["created"] or "")[:10]} for b in badges[:40]],
        "nb_badges": len(badges),
        "nb_images_videos": (e["n_media"], e["n_videos"]) if e else None,
        "enrichi": bool(e),
    }


def make_sheet(paths: list[Path], out: Path) -> bool:
    """Planche contact JPEG (icône + miniatures) pour noter vite. Facultatif : nécessite Pillow."""
    try:
        from PIL import Image
    except ImportError:
        return False
    imgs = []
    for p in paths:
        try:
            imgs.append(Image.open(p).convert("RGB"))
        except Exception:
            pass
    if not imgs:
        return False
    W, H = 768, 432
    icon, thumbs = (imgs[0], imgs[1:]) if paths and paths[0].name.startswith("icon") else (None, imgs)
    cols = 2
    rows = max(1, (len(thumbs) + 1) // 2)
    sheet = Image.new("RGB", (W * cols + (300 if icon else 0), H * rows), (20, 20, 24))
    x0 = 0
    if icon:
        sheet.paste(icon.resize((280, 280)), (10, 10))
        x0 = 300
    for i, t in enumerate(thumbs):
        sheet.paste(t.resize((W, H)), (x0 + (i % cols) * W, (i // cols) * H))
    sheet.save(out, "JPEG", quality=82)
    return True


def export_batch(conn: sqlite3.Connection, client, n: int, root: Path, strategy: str = "mixed",
                 seed: int | None = None, enrich_missing: bool = True, log=print) -> Path:
    from . import enrich as enrich_mod

    games = select_games(conn, n, strategy, seed)
    if not games:
        raise RuntimeError("Aucun jeu à noter (tous notés, ou base vide : lance d'abord la collecte).")
    root.mkdir(parents=True, exist_ok=True)
    (root / "GRILLE.md").write_text(GRILLE, encoding="utf-8")
    lot = next_lot_dir(root)
    ids = [g["universe_id"] for g in games]
    errors: list[str] = []
    if enrich_missing:
        have = {r[0] for r in conn.execute(
            f"SELECT universe_id FROM enrich WHERE universe_id IN ({','.join('?' * len(ids))})", ids)}
        for uid in ids:
            if uid not in have:
                try:
                    enrich_mod.save(conn, enrich_mod.fetch_one(client, uid))
                except Exception as e:  # la fiche sera simplement moins riche
                    errors.append(f"enrichissement {uid} : {e}")
        conn.commit()
    icons = client.get_icons(ids, errors)
    thumbs = client.game_thumbnails(ids, errors=errors)
    index = []
    for i, g in enumerate(games, 1):
        uid = g["universe_id"]
        fiche = build_fiche(conn, uid)
        d = lot / f"{i:02d}_{uid}_{_slug(fiche['nom'])}"
        d.mkdir()
        files = []
        for name, url in [("icon.png", icons.get(uid))] + [(f"thumb_{k}.png", u) for k, u in enumerate(thumbs.get(uid, []), 1)]:
            if not url:
                continue
            try:
                (d / name).write_bytes(client.download(url))
                files.append(d / name)
            except Exception as e:
                errors.append(f"image {uid} {name} : {e}")
        if make_sheet(files, d / "planche.jpg"):
            fiche["planche"] = "planche.jpg"
        fiche["images"] = [f.name for f in files]
        (d / "fiche.json").write_text(json.dumps(fiche, ensure_ascii=False, indent=2), encoding="utf-8")
        index.append({"universe_id": uid, "dossier": d.name, "nom": fiche["nom"], "genre": fiche["genre"]})
        log(f"  {i}/{len(games)} {fiche['nom']}")
    (lot / "lot.json").write_text(json.dumps({"cree_le": now_iso(), "strategie": strategy, "jeux": index,
                                              "pools": {str(g["universe_id"]): g["pool"] for g in games},
                                              "erreurs": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    template = [{"universe_id": x["universe_id"], "_nom": x["nom"], **{k: None for k in WEIGHTS},
                 **{k: "" for k in TEXT_FIELDS}, "retention_hooks": ""} for x in index]
    (lot / "notes_modele.json").write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    return lot


# ------------------------------------------------------------------ import
def _clamp(v):
    if v is None or v == "":
        return None
    return max(0.0, min(100.0, float(v)))


def normalize_hooks(v) -> str | None:
    if v is None:
        return None
    items = v if isinstance(v, list) else str(v).split(",")
    keys = []
    for it in items:
        k = str(it).strip().lower().replace(" ", "_").replace("-", "_")
        if k in HOOKS and k not in keys:
            keys.append(k)
    return ",".join(keys)


def import_notes(conn: sqlite3.Connection, path: str | Path, reviewer: str = "claude") -> int:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("notes") or data.get("jeux") or [data]
    n = 0
    for r in data:
        uid = r.get("universe_id")
        if not uid:
            continue
        rec = {k: _clamp(r.get(k)) for k in WEIGHTS}
        rec["design_score"] = design_score(rec)
        if rec["design_score"] is None:
            continue
        rec.update({k: (str(r[k]).strip() or None) if r.get(k) is not None else None for k in TEXT_FIELDS})
        rec["retention_hooks"] = normalize_hooks(r.get("retention_hooks"))
        cols = ["universe_id", "reviewed_at", "reviewer", *WEIGHTS, "design_score", *TEXT_FIELDS, "retention_hooks"]
        vals = [int(uid), now_iso(), r.get("reviewer") or reviewer, *(rec[k] for k in cols[3:])]
        conn.execute(f"INSERT OR REPLACE INTO design_reviews({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        n += 1
    conn.commit()
    return n
