"""Captures EN JEU (la vraie DA, pas la miniature).

Sur Windows, ce module ouvre chaque jeu dans le client Roblox, attend le chargement,
capture l'arrivée (menu ou spawn), lit l'écran avec l'OCR de Windows pour fermer les fenêtres
et appuyer sur PLAY, puis capture le jeu, une vue dézoomée et une vue retournée. Environ 90 s par jeu,
aucune IA. Le texte des menus est gardé (textes.json) : il révèle les modes et systèmes du jeu.

Ensuite il mesure chaque capture par script (stdlib seulement) :
- monde (centre de l'écran) : luminosité, contraste, saturation, chaud/froid, 6 couleurs
  dominantes, part de ciel ;
- interface (bords de l'écran) : quantité d'interface (contours), saturation des boutons,
  côté le plus chargé (gauche/droite/haut/bas).

Important :
- Le jeu est lancé avec le compte connecté dans l'appli Roblox du PC : utilise un
  COMPTE SECONDAIRE (une connexion automatique peut être vue comme un usage de robot).
- Le PC est occupé pendant les captures (la fenêtre Roblox passe devant) : lance-le
  quand tu n'utilises pas l'ordinateur (lancer_captures.bat), Ctrl+C pour arrêter.

Commandes :
  python -m roblox_tracker captures                 leaders de chaque thème + jeux récents qui percent
  python -m roblox_tracker captures --theme "ragdoll / physique" --n 20
  python -m roblox_tracker captures --ids 123,456   (universe ids)
  python -m roblox_tracker captures --analyser      re-mesure les captures déjà prises
"""
from __future__ import annotations

import argparse
import colorsys
import datetime as dt
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOSSIER = ROOT / "data" / "captures"
BASE = ROOT / "data" / "captures.db"
RELIRE_APRES_JOURS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
  universe_id INTEGER, place_id INTEGER, nom TEXT, date TEXT, n_images INTEGER,
  mesures TEXT, PRIMARY KEY (universe_id, date));
"""

# --------------------------------------------------------------------------- Windows

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    U32 = ctypes.windll.user32

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


def _fenetre_roblox():
    """La plus grande fenêtre visible titrée « Roblox » (le jeu), ou None.
    Recherchée à nouveau avant chaque capture : l'écran de lancement a aussi ce titre puis disparaît."""
    trouvees = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if U32.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(64)
            U32.GetWindowTextW(h, buf, 64)
            if buf.value == "Roblox":
                r = RECT()
                U32.GetWindowRect(h, ctypes.byref(r))
                trouvees.append(((r.right - r.left) * (r.bottom - r.top), h))
        return True

    U32.EnumWindows(proto(cb), 0)
    trouvees = [t for t in trouvees if t[0] > 200 * 200]
    return max(trouvees)[1] if trouvees else None


def _rect(h):
    r = RECT()
    U32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _touche(vk: int, duree: float):
    U32.keybd_event(vk, 0, 0, 0)
    time.sleep(duree)
    U32.keybd_event(vk, 0, 2, 0)


def _tourner_camera(h):
    """Clic droit maintenu + glisser : tourne la caméra d'environ 180°."""
    l, t, r, b = _rect(h)
    cx, cy = (l + r) // 2, (t + b) // 2
    U32.SetCursorPos(cx, cy)
    U32.mouse_event(0x0008, 0, 0, 0, 0)  # droit enfoncé
    for _ in range(30):
        U32.mouse_event(0x0001, 25, 0, 0, 0)  # déplacement relatif
        time.sleep(0.02)
    U32.mouse_event(0x0010, 0, 0, 0, 0)  # droit relâché


PS_CAPTURE = r"""
Add-Type -AssemblyName System.Drawing
$b = New-Object System.Drawing.Bitmap({w}, {h})
$g = [System.Drawing.Graphics]::FromImage($b)
$g.CopyFromScreen({x}, {y}, 0, 0, $b.Size)
$codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object {{ $_.MimeType -eq 'image/jpeg' }}
$p = New-Object System.Drawing.Imaging.EncoderParameters(1)
$p.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]85)
$b.Save('{jpg}', $codec, $p)
$s = New-Object System.Drawing.Bitmap($b, 192, 108)
$s.Save('{bmp}', [System.Drawing.Imaging.ImageFormat]::Bmp)
"""


def _capturer(h, jpg: Path, bmp: Path) -> bool:
    l, t, r, b = _rect(h)
    w, hh = r - l, b - t
    if w < 200 or hh < 200:
        return False
    ps = PS_CAPTURE.format(w=w, h=hh, x=l, y=t, jpg=str(jpg).replace("'", "''"), bmp=str(bmp).replace("'", "''"))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30)
    return jpg.exists() and bmp.exists()


def _fermer_roblox():
    subprocess.run(["taskkill", "/IM", "RobloxPlayerBeta.exe", "/F"], capture_output=True)


PS_OCR = r"""
param([string]$chemin)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
Add-Type -AssemblyName System.Drawing
$src = [System.Drawing.Image]::FromFile($chemin)
$big = New-Object System.Drawing.Bitmap(($src.Width * 2), ($src.Height * 2))
$g = [System.Drawing.Graphics]::FromImage($big)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($src, 0, 0, $big.Width, $big.Height)
$tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), 'thecollector_ocr_' + [guid]::NewGuid().ToString() + '.png')
$big.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $big.Dispose(); $src.Dispose()
$f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
$s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($e -eq $null) { $e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US')) }
$r = Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$i = 0
$s.Dispose(); Remove-Item $tmp -ErrorAction SilentlyContinue
foreach ($l in $r.Lines) { foreach ($w in $l.Words) { $q = $w.BoundingRect; "$i`t$($w.Text)`t$([int]($q.X/2))`t$([int]($q.Y/2))`t$([int]($q.Width/2))`t$([int]($q.Height/2))" }; $i++ }
"""

MOTS_ERREUR = ("error code", "permission to join", "join error", "disconnected", "kicked", "failed to", "not available")
MOTS_FERMER = ("claim", "collect", "close", "continue", "skip", "okay", "ok", "later", "thanks")
MOTS_BOUTIQUE = ("shop", "store", "boutique", "market")
MOTS_JOUER = ("play", "start", "jouer", "deploy", "spawn", "begin", "quickplay")  # jamais "join" (rejoindre un groupe)


def ocr(jpg: Path) -> list[dict]:
    """Texte à l'écran avec position (OCR intégré à Windows 10/11, sans installation). [] si indisponible."""
    if not jpg.exists():
        return []
    ps1 = ROOT / "data" / "ocr.ps1"
    if not ps1.exists() or ps1.read_text(encoding="utf-8-sig") != PS_OCR:
        ps1.write_text(PS_OCR, encoding="utf-8-sig")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), str(jpg)],
                           capture_output=True, timeout=60)
        out = r.stdout.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return []
    mots = []
    for l in out.splitlines():
        c = l.split("\t")
        if len(c) == 6 and c[2].lstrip("-").isdigit():
            mots.append({"ligne": int(c[0]), "texte": c[1], "x": int(c[2]), "y": int(c[3]), "w": int(c[4]), "h": int(c[5])})
    return mots


def _lignes(mots: list[dict]) -> list[str]:
    L = {}
    for m in mots:
        L.setdefault(m["ligne"], []).append(m["texte"])
    return [" ".join(v) for _, v in sorted(L.items())]


def _proche(a: str, b: str) -> bool:
    """Égal, ou une seule lettre mal lue (même longueur) pour les mots de 4 lettres et plus
    (polices pixel : A lu R, D lu O...)."""
    if a == b:
        return True
    return len(b) >= 4 and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def _cible(mots: list[dict], cles: tuple[str, ...], deja: list | None = None) -> dict | None:
    """Le plus gros mot (bouton) proche d'une des clés, pas déjà cliqué au même endroit."""
    deja = deja or []
    ok = []
    for m in mots:
        t = m["texte"].lower().strip(".!:?")
        if any(_proche(t, c) for c in cles) and not any(abs(m["x"] - x) < 20 and abs(m["y"] - y) < 20 for x, y in deja):
            ok.append(m)
    return max(ok, key=lambda m: m["h"] * m["w"]) if ok else None


def _cliquer(h, m: dict):
    l, t, _, _ = _rect(h)
    x, y = l + m["x"] + m["w"] // 2, t + m["y"] + m["h"] // 2
    U32.SetCursorPos(x - 12, y - 6)
    time.sleep(0.15)
    for _ in range(4):  # Roblox ne voit le bouton qu'après un vrai mouvement de souris
        U32.mouse_event(0x0001, 3, 1, 0, 0)
        time.sleep(0.05)
    U32.SetCursorPos(x, y)
    time.sleep(0.1)
    U32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.08)
    U32.mouse_event(0x0004, 0, 0, 0, 0)


def _molette(h, crans: int):
    l, t, r, b = _rect(h)
    U32.SetCursorPos((l + r) // 2, (t + b) // 2)
    for _ in range(abs(crans)):
        U32.mouse_event(0x0800, 0, 0, 120 if crans > 0 else -120, 0)
        time.sleep(0.05)


def _premier_plan(h) -> bool:
    for _ in range(3):
        U32.keybd_event(0x12, 0, 0, 0)  # Alt : Windows autorise alors le changement de fenêtre
        U32.SetForegroundWindow(h)
        U32.keybd_event(0x12, 0, 2, 0)
        time.sleep(0.4)
        if U32.GetForegroundWindow() == h:
            return True
    return False


def _shot(h, dossier: Path, nom: str) -> int:
    h = _fenetre_roblox() or h
    _premier_plan(h)
    return int(_capturer(h, dossier / f"{nom}.jpg", dossier / f"{nom}.bmp"))


def capturer_jeu(place_id: int, dossier: Path) -> int:
    """Ouvre le jeu ; capture l'arrivée (menu ou spawn) ; lit l'écran (OCR) pour fermer les fenêtres
    et appuyer sur PLAY ; capture le jeu, une vue dézoomée et une vue retournée ; ferme.
    Écrit textes.json (texte des menus = indices de game design). Renvoie le nombre d'images."""
    _fermer_roblox()
    time.sleep(1)
    os.startfile(f"roblox://experiences/start?placeId={place_id}")  # type: ignore[attr-defined]
    h = None
    for _ in range(60):  # attendre la fenêtre (60 s max)
        time.sleep(1)
        h = _fenetre_roblox()
        if h:
            break
    if not h:
        _fermer_roblox()
        return 0
    time.sleep(6)
    h = _fenetre_roblox() or h
    U32.ShowWindow(h, 3)  # maximisée
    dossier.mkdir(parents=True, exist_ok=True)
    for f in dossier.glob("*"):  # une seule série d'images par jour
        f.unlink()
    # attendre que le jeu soit chargé : image stable ET (assez de texte à l'écran OU image claire)
    # au lieu d'attendre 30 s à chaque fois (gain moyen ~15 s par jeu)
    time.sleep(6)
    avant, debut = None, time.time()
    while time.time() - debut < 34:
        h = _fenetre_roblox() or h
        if _shot(h, dossier, "tmp"):
            px = lire_bmp(dossier / "tmp.bmp")[2]
            if avant is not None:
                diff = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) for a, b in zip(px[::7], avant[::7])) / (3 * len(px[::7]))
                lum = sum(sum(c) for c in px[::7]) / (3 * len(px[::7]))
                if diff < 6 and (lum > 75 or len(ocr(dossier / "tmp.jpg")) >= 6):
                    break
            avant = px
        time.sleep(3)
    h = _fenetre_roblox()
    if not h:
        _fermer_roblox()
        return 0
    deja: list = []
    textes = {"arrivee": [], "jeu": [], "clics": []}
    n = _shot(h, dossier, "1-arrivee")
    mots = ocr(dossier / "1-arrivee.jpg") if n else []
    textes["arrivee"] = _lignes(mots)
    tout = " ".join(textes["arrivee"]).lower()
    if (n and any(e in tout for e in MOTS_ERREUR)) or (n and not mots and _ecran_erreur(dossier / "1-arrivee.bmp")):
        for f in dossier.glob("*"):
            f.unlink()
        (dossier.parent / "erreur.txt").write_text(" | ".join(textes["arrivee"])[:500] or "écran d'erreur", encoding="utf-8")
        _fermer_roblox()
        return 0
    # fermer jusqu'à 2 fenêtres (récompenses, nouveautés), puis PLAY si c'est un menu
    for _ in range(3):
        c = _cible(mots, MOTS_FERMER, deja)
        if not c:
            break
        _cliquer(h, c)
        deja.append((c["x"], c["y"]))
        textes["clics"].append(c["texte"])
        time.sleep(2)
        _shot(h, dossier, "tmp")
        mots = ocr(dossier / "tmp.jpg")
    # PLAY peut ouvrir un sous-menu (choix de carte, de mode) : jusqu'à 3 PLAY de suite
    for _ in range(3):
        c = _cible(mots, MOTS_JOUER, deja)
        if not c:
            break
        _cliquer(h, c)
        deja.append((c["x"], c["y"]))
        textes["clics"].append(c["texte"])
        time.sleep(5)
        _shot(h, dossier, "tmp")
        mots = ocr(dossier / "tmp.jpg")
        textes.setdefault("menus", []).append(_lignes(mots)[:40])
        c = _cible(mots, MOTS_FERMER, deja)
        if c:
            _cliquer(h, c)
            deja.append((c["x"], c["y"]))
            textes["clics"].append(c["texte"])
            time.sleep(2)
            _shot(h, dossier, "tmp")
            mots = ocr(dossier / "tmp.jpg")
    for f in dossier.glob("tmp.*"):
        f.unlink()
    n += _shot(h, dossier, "2-jeu")
    textes["jeu"] = _lignes(ocr(dossier / "2-jeu.jpg"))
    _premier_plan(h)
    _molette(h, -6)  # dézoomer (la touche O ne passe pas toujours)
    time.sleep(1)
    n += _shot(h, dossier, "3-recul")
    _tourner_camera(h)
    time.sleep(1.5)
    n += _shot(h, dossier, "4-retour")
    mots = ocr(dossier / "4-retour.jpg")
    c = _cible(mots, MOTS_BOUTIQUE)
    if c:
        _cliquer(h, c)
        textes["clics"].append(c["texte"])
        time.sleep(2.5)
        if _shot(h, dossier, "5-boutique"):
            n += 1
            textes["boutique"] = _lignes(ocr(dossier / "5-boutique.jpg"))
    (dossier / "textes.json").write_text(json.dumps(textes, ensure_ascii=False, indent=1), encoding="utf-8")
    _fermer_roblox()
    return n


# --------------------------------------------------------------------------- mesures (stdlib)

def lire_bmp(p: Path) -> tuple[int, int, list[tuple[int, int, int]]]:
    d = p.read_bytes()
    off = struct.unpack_from("<I", d, 10)[0]
    w, h = struct.unpack_from("<ii", d, 18)
    bpp = struct.unpack_from("<H", d, 28)[0]
    pas = bpp // 8
    ligne = (w * pas + 3) & ~3
    px = []
    for y in range(abs(h)):
        yy = (abs(h) - 1 - y) if h > 0 else y
        base = off + yy * ligne
        for x in range(w):
            b, g, r = d[base + x * pas: base + x * pas + 3]
            px.append((r, g, b))
    return w, abs(h), px


def _hex(c):
    return "#%02x%02x%02x" % c


def mesurer(p: Path) -> dict:
    w, h, px = lire_bmp(p)
    monde, ui = [], {"gauche": [], "droite": [], "haut": [], "bas": []}
    for i, c in enumerate(px):
        x, y = i % w, i // w
        fx, fy = x / w, y / h
        if 0.15 <= fx <= 0.85 and 0.12 <= fy <= 0.80:
            monde.append(c)
        if fx < 0.14:
            ui["gauche"].append((x, y))
        elif fx > 0.86:
            ui["droite"].append((x, y))
        elif fy < 0.10:
            ui["haut"].append((x, y))
        elif fy > 0.86:
            ui["bas"].append((x, y))

    def stats(cs):
        L, S, V, chaud = [], [], [], 0
        for r, g, b in cs:
            hh, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            L.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
            S.append(s)
            V.append(v)
            if s > 0.15 and (hh < 0.17 or hh > 0.92):
                chaud += 1
        n = max(len(cs), 1)
        m = sum(L) / n
        return {"lumi": round(m / 2.55), "contraste": round((sum((l - m) ** 2 for l in L) / n) ** 0.5 / 2.55),
                "satur": round(100 * sum(S) / n), "chaud": round(100 * chaud / n)}

    res = {"monde": stats(monde)}
    # couleurs dominantes du monde (quantification 3 bits)
    q = {}
    for r, g, b in monde:
        k = (r >> 5, g >> 5, b >> 5)
        q.setdefault(k, [0, 0, 0, 0])
        a = q[k]
        a[0] += r; a[1] += g; a[2] += b; a[3] += 1
    top = sorted(q.values(), key=lambda a: -a[3])[:6]
    res["couleurs"] = [{"hex": _hex((a[0] // a[3], a[1] // a[3], a[2] // a[3])), "part": round(100 * a[3] / max(len(monde), 1))} for a in top]
    # ciel : haut de l'image, bleu clair
    ciel = 0
    for i, (r, g, b) in enumerate(px[: w * int(h * 0.3)]):
        if b > 150 and b > r + 15:
            ciel += 1
    res["ciel"] = round(100 * ciel / max(w * int(h * 0.3), 1))
    # interface : densité de contours forts sur les bords (boutons = contours + aplats saturés)
    def lum(x, y):
        r, g, b = px[y * w + x]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    dens = {}
    for cote, pts in ui.items():
        e = 0
        for x, y in pts:
            if x + 1 < w and abs(lum(x, y) - lum(x + 1, y)) > 60:
                e += 1
        dens[cote] = round(100 * e / max(len(pts), 1), 1)
    res["interface"] = dens
    res["interface_total"] = round(sum(dens.values()) / 4, 1)
    return res


def mesurer_jeu(d: Path) -> dict:
    bmps = sorted(d.glob("*.bmp"))
    jeu = [b for b in bmps if not b.name.startswith(("1-", "5-"))] or bmps  # le monde : vues après PLAY
    ms = [mesurer(b) for b in jeu]
    if not ms:
        return {}
    moy = lambda k, s: round(sum(m[k][s] for m in ms) / len(ms))  # noqa: E731
    r = {"images": len(bmps),
         "monde": {s: moy("monde", s) for s in ("lumi", "contraste", "satur", "chaud")},
         "ciel": round(sum(m["ciel"] for m in ms) / len(ms)),
         "couleurs": ms[0]["couleurs"],
         "interface_depart": ms[0]["interface"],
         "interface_total": ms[0]["interface_total"]}
    arr = [b for b in bmps if b.name.startswith("1-")]
    if arr and jeu != bmps:
        a = mesurer(arr[0])
        r["menu"] = {"monde": a["monde"], "couleurs": a["couleurs"]}
    t = d / "textes.json"
    if t.exists():
        tx = json.loads(t.read_text(encoding="utf-8"))
        r["textes"] = tx
        r["menu_principal"] = bool(_cible([{"texte": w, "h": 1, "w": 1} for l in tx.get("arrivee", []) for w in l.split()], MOTS_JOUER))
    return r


# --------------------------------------------------------------------------- vérification avant lancement

def _json(url: str, data: bytes | None = None):
    import urllib.request
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "TheCollector/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def verifier(jeux: list[tuple[int, int, str]], age_compte: int) -> tuple[list[tuple[int, int, str]], list[str]]:
    """Garde les jeux encore en ligne et jouables par le compte (âge minimum). Renvoie (ok, raisons des sautés)."""
    ok, sautes = [], []
    info = {}
    for i in range(0, len(jeux), 50):
        ids = ",".join(str(u) for u, _, _ in jeux[i:i + 50])
        try:
            for d in _json(f"https://games.roblox.com/v1/games?universeIds={ids}").get("data", []):
                info[d["id"]] = d
        except Exception:  # noqa: BLE001
            pass
    for u, place, nom in jeux:
        try:
            a = _json("https://apis.roblox.com/experience-guidelines-api/experience-guidelines/get-age-recommendation",
                      json.dumps({"universeId": str(u)}).encode())
            mini = a["ageRecommendationDetails"]["summary"]["ageRecommendation"].get("minimumAge") or 0
        except Exception:  # noqa: BLE001
            mini = 0
        time.sleep(0.3)
        if mini > age_compte:
            sautes.append(f"{nom} : réservé aux {mini}+ (ton compte : {age_compte})")
            continue
        d = info.get(u)
        cache = d is None or not d.get("rootPlaceId") or "UNAVAILABLE" in (d.get("name") or "")
        if cache and mini < 16:
            # caché au public sans raison d'âge : retiré, privé ou en modération
            sautes.append(f"{nom} : plus disponible (retiré, privé ou en modération)")
            continue
        if not cache:
            place = d["rootPlaceId"]
        ok.append((u, place, nom))
    return ok, sautes


def _ecran_erreur(bmp: Path) -> bool:
    """Fenêtre d'erreur Roblox (gris foncé, presque sans couleur) au lieu du jeu."""
    try:
        m = mesurer(bmp)["monde"]
    except Exception:  # noqa: BLE001
        return True
    return m["lumi"] < 22 and m["satur"] < 20


# --------------------------------------------------------------------------- choix des jeux

def jeux_a_capturer(conn: sqlite3.Connection, theme: str | None = None, n: int = 120) -> list[tuple[int, int, str]]:
    from .themes import THEMES
    q = """SELECT g.universe_id, g.root_place_id, g.name, m.playing_avg FROM games g JOIN metrics m ON m.universe_id=g.universe_id
           WHERE g.root_place_id IS NOT NULL AND g.created >= date('now','-18 months') AND m.visits >= 300000
           ORDER BY m.playing_avg DESC"""
    rows = conn.execute(q).fetchall()
    out, vus = [], set()
    themes = {theme: THEMES[theme]} if theme else THEMES
    for t, rx in themes.items():
        r = re.compile(rx)
        k = 0
        for u, p, nom, moy in rows:
            if u not in vus and r.search((nom or "").lower()):
                out.append((u, p, nom)); vus.add(u); k += 1
                if k >= (n if theme else 6):
                    break
        # les jeux du thème qui ont ÉCHOUÉ (ceux du topo : beaucoup de visites, < 60 joueurs)
        if theme:
            from .topo import echecs
            for e in echecs(conn, t, 8):
                if e["u"] not in vus:
                    pl = conn.execute("SELECT root_place_id FROM games WHERE universe_id=?", (e["u"],)).fetchone()
                    if pl and pl[0]:
                        out.append((e["u"], pl[0], e["nom"])); vus.add(e["u"])
    if not theme:
        for u, p, nom, moy in rows[:40]:
            if u not in vus:
                out.append((u, p, nom)); vus.add(u)
    return out


def _deja_fait(cdb, u) -> bool:
    """Capturé il y a moins de 30 jours AVEC la vue en jeu (format après PLAY)."""
    r = cdb.execute("SELECT MAX(date) FROM captures WHERE universe_id=? AND n_images>0", (u,)).fetchone()[0]
    if not r or (dt.date.today() - dt.date.fromisoformat(r)).days >= RELIRE_APRES_JOURS:
        return False
    return (DOSSIER / str(u) / r / "2-jeu.jpg").exists()


def connexion_captures() -> sqlite3.Connection:
    BASE.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(BASE)
    c.executescript(SCHEMA)
    return c


def derniere(u: int) -> tuple[dict, list[Path]]:
    """Mesures + images de la dernière capture d'un jeu (pour le topo)."""
    if not BASE.exists():
        return {}, []
    c = sqlite3.connect(BASE)
    r = c.execute("SELECT date, mesures FROM captures WHERE universe_id=? AND n_images>0 ORDER BY date DESC LIMIT 1", (u,)).fetchone()
    if not r:
        return {}, []
    d = DOSSIER / str(u) / r[0]
    if (d / "erreur.txt").exists():  # capture marquée fausse (écran d'erreur)
        return {}, []
    return json.loads(r[1] or "{}"), sorted(d.glob("*.jpg"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m roblox_tracker captures")
    p.add_argument("--theme")
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--ids", help="universe ids séparés par des virgules")
    p.add_argument("--age", type=int, default=int(os.environ.get("AGE_COMPTE_ROBLOX", "13")),
                   help="âge du compte Roblox utilisé (13, 16 ou 18) : les jeux réservés aux plus vieux sont sautés")
    p.add_argument("--tout", action="store_true", help="tous les thèmes : 20 leaders + les échecs de chacun (une nuit)")
    p.add_argument("--refaire", action="store_true", help="recapturer même si fait il y a moins de 30 jours")
    p.add_argument("--analyser", action="store_true", help="re-mesurer les captures existantes")
    p.add_argument("--db", default=str(ROOT / "data" / "roblox.db"))
    a = p.parse_args(argv)
    cdb = connexion_captures()
    if a.analyser:
        for u, date in cdb.execute("SELECT universe_id, date FROM captures").fetchall():
            m = mesurer_jeu(DOSSIER / str(u) / date)
            cdb.execute("UPDATE captures SET mesures=? WHERE universe_id=? AND date=?", (json.dumps(m), u, date))
        cdb.commit()
        print("Mesures recalculées.")
        return 0
    verrou = ROOT / "data" / "captures.lock"
    if verrou.exists() and time.time() - verrou.stat().st_mtime < 3 * 3600 and not a.analyser:
        print("Des captures tournent déjà (data/captures.lock). Ferme l'autre fenêtre, ou supprime ce fichier si elle est fermée.")
        return 1
    if sys.platform != "win32":
        print("Les captures en jeu ne marchent que sur Windows (client Roblox).")
        return 1
    conn = sqlite3.connect(os.environ.get("ROBLOX_TRACKER_DB", a.db))
    if a.ids:
        ids = [int(x) for x in a.ids.split(",") if x.strip().isdigit()]
        jeux = [(u, p_, n) for u, p_, n in conn.execute(
            f"SELECT universe_id, root_place_id, name FROM games WHERE universe_id IN ({','.join('?' * len(ids))})", ids)]
    elif a.tout:
        from .themes import THEMES
        jeux, vus = [], set()
        for t in THEMES:
            for j in jeux_a_capturer(conn, t, a.n):
                if j[0] not in vus:
                    jeux.append(j); vus.add(j[0])
    else:
        jeux = jeux_a_capturer(conn, a.theme, a.n)
    if not a.refaire:
        jeux = [j for j in jeux if not _deja_fait(cdb, j[0])]
    jeux, sautes = verifier(jeux, a.age)
    for r in sautes:
        print("Sauté :", r)
    print(f"{len(jeux)} jeux à capturer (~{len(jeux) * 65 // 60} min). Compte SECONDAIRE conseillé. Ctrl+C pour arrêter.")
    date = dt.date.today().isoformat()
    verrou.write_text(str(os.getpid()))
    # empêcher la veille et l'extinction de l'écran PENDANT les captures seulement (rien n'est changé dans Windows)
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)
    try:
        for i, (u, place, nom) in enumerate(jeux, 1):
            d = DOSSIER / str(u) / date
            n = capturer_jeu(place, d)
            m = mesurer_jeu(d) if n else {}
            cdb.execute("INSERT OR REPLACE INTO captures VALUES (?,?,?,?,?,?)", (u, place, nom, date, n, json.dumps(m)))
            cdb.commit()
            print(f"[{i}/{len(jeux)}] {nom} : {n} images")
    except KeyboardInterrupt:
        _fermer_roblox()
        print("Arrêté.")
    finally:
        verrou.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
