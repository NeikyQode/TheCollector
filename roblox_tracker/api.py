"""Client pour les API publiques Roblox (aucune clé requise).

Découverte :
- Explore     apis.roblox.com/explore-api/v1/get-sorts, get-sort-content
- Recherche   apis.roblox.com/search-api/omni-search
- Créateurs   games.roblox.com/v2/users/{id}/games, v2/groups/{id}/gamesV2
Détails / stats :
- games.roblox.com/v1/games?universeIds=        (50 par requête)
- games.roblox.com/v1/games/votes?universeIds=  (50 par requête)
- thumbnails.roblox.com/v1/games/icons          (100 par requête)
Enrichissement (1 requête par jeu) :
- Game passes  apis.roblox.com/game-passes/v1/universes/{id}/game-passes (repli : games.roblox.com/v1/games/{id}/game-passes)
- Badges       badges.roblox.com/v1/universes/{id}/badges (avec nb d'obtentions total / 24 h)
- Médias       games.roblox.com/v2/games/{id}/media
- Liens        games.roblox.com/v1/games/{id}/social-links/list
- Créateurs    users.roblox.com/v1/users/{id}, groups.roblox.com/v1/groups/{id}

Uniquement la bibliothèque standard. Limiteur de débit par endpoint, thread-safe, connexions HTTPS
réutilisées (keep-alive) et réponses compressées (gzip).
games.roblox.com annonce 300 requêtes / 60 s (en-têtes x-ratelimit-*).
"""
from __future__ import annotations

import gzip
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from typing import Any, Iterable, Iterator

EXPLORE_BASE = "https://apis.roblox.com/explore-api/v1"
SEARCH_URL = "https://apis.roblox.com/search-api/omni-search"
GAMES_V1 = "https://games.roblox.com/v1"
GAMES_V2 = "https://games.roblox.com/v2"
UNIVERSES_BASE = "https://apis.roblox.com/universes/v1"
GAMEPASS_BASE = "https://apis.roblox.com/game-passes/v1"
BADGES_BASE = "https://badges.roblox.com/v1"
THUMBS_BASE = "https://thumbnails.roblox.com/v1"
USERS_BASE = "https://users.roblox.com/v1"
GROUPS_BASE = "https://groups.roblox.com/v1"

USER_AGENT = "TheCollector/0.2 (analyse de tendances Roblox)"
BATCH_SIZE = 50

# Requêtes par seconde max par domaine (marge sous les limites constatées).
DEFAULT_RATES: dict = {
    "games.roblox.com": 4.5,      # 300 / 60 s annoncé
    "apis.roblox.com": 4.0,
    "badges.roblox.com": 4.0,
    "thumbnails.roblox.com": 4.0,
    "users.roblox.com": 2.0,
    "groups.roblox.com": 2.0,
    # v1/games (300 / 60 s) est partagé : relevés normaux 3,5/s + IDs aléatoires 0,8/s (limite cachée sévère)
    ("games.roblox.com", "/v1/games"): 3.5,
    ("games.roblox.com", "/v1/games@random"): 0.8,
    ("games.roblox.com", "/v1/games/votes@random"): 0.5,
    ("thumbnails.roblox.com", "/v1/games/icons@random"): 0.5,
}


class RobloxAPIError(RuntimeError):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


def chunked(items: list, size: int) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def endpoint_key(url: str) -> tuple[str, str]:
    """(domaine, chemin avec les nombres remplacés par #) : Roblox limite chaque endpoint séparément
    (ex. groups/#/gamesV2 = 30/min, badges = 100/min, games/votes = 200/min, v1/games = 300/min)."""
    parts = urllib.parse.urlsplit(url)
    path = "/".join("#" if seg.isdigit() else seg for seg in parts.path.split("/"))
    return parts.hostname or "", path


def parse_rate_header(value: str | None) -> float | None:
    """'300, 300;w=60' -> 5.0 requêtes / s."""
    if not value:
        return None
    try:
        first = value.split(",")[-1].strip()  # forme '300;w=60'
        n, _, rest = first.partition(";")
        w = float(rest.split("=", 1)[1]) if "w=" in rest else 60.0
        return float(n) / w if float(n) > 0 else None
    except (ValueError, IndexError):
        return None


class HostLimiter:
    """Espace les requêtes vers un même endpoint. S'aligne sur x-ratelimit-limit et ralentit après un 429."""

    def __init__(self, rate: float):
        self.interval = 1.0 / rate
        self.base_interval = self.interval
        self.next_at = 0.0
        self.lock = threading.Lock()

    def learn(self, announced_rate: float) -> None:
        """Ne jamais dépasser ~90 % du débit annoncé par le serveur."""
        safe = 1.0 / (announced_rate * 0.9)
        with self.lock:
            if safe > self.base_interval:
                self.base_interval = safe
                self.interval = max(self.interval, safe)

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at)
            self.next_at = at + self.interval
        if at > now:
            time.sleep(at - now)

    def penalize(self, seconds: float) -> None:
        with self.lock:
            self.next_at = max(self.next_at, time.monotonic() + seconds)
            self.interval = min(max(self.interval * 1.5, self.base_interval), max(5.0, self.base_interval))

    def relax(self) -> None:
        with self.lock:
            if self.interval > self.base_interval:
                self.interval = max(self.base_interval, self.interval * 0.98)


class RobloxClient:
    def __init__(self, timeout: float = 20.0, max_retries: int = 8, rates: dict | None = None,
                 api_key: str | None = None, keep_alive: bool = True) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.rates = {**DEFAULT_RATES, **(rates or {})}
        self.limiters: dict[tuple[str, str], HostLimiter] = {}
        self.throttled = 0  # nb de réponses 429 reçues
        self._lim_lock = threading.Lock()
        self._count_lock = threading.Lock()
        self.api_key = api_key or os.environ.get("ROBLOX_OPEN_CLOUD_KEY") or None  # prévu pour plus tard
        self.session_id = str(uuid.uuid4())
        self.requests_done = 0
        self.social_disabled = False  # passe à True si social-links exige une authentification
        # Connexions HTTPS réutilisées (une par thread et par domaine) : évite une poignée de main TLS
        # à chaque requête. Désactivé si un proxy système est configuré (on repasse alors par urllib).
        proxies = urllib.request.getproxies()
        self.keep_alive = keep_alive and not (proxies.get("https") or proxies.get("http"))
        self._local = threading.local()

    def _limiter(self, key: tuple[str, str]) -> HostLimiter:
        with self._lim_lock:
            if key not in self.limiters:
                rate = self.rates.get(key) or self.rates.get(key[0], 3.0)
                self.limiters[key] = HostLimiter(rate)
            return self.limiters[key]

    def _count(self, throttled: bool = False) -> None:
        with self._count_lock:
            if throttled:
                self.throttled += 1
            else:
                self.requests_done += 1

    # ------------------------------------------------------------------ HTTP
    def _conn(self, scheme: str, host: str, port: int | None, fresh: bool = False):
        pool = getattr(self._local, "pool", None)
        if pool is None:
            pool = self._local.pool = {}
        k = (scheme, host, port)
        if fresh and k in pool:
            pool.pop(k).close()
        if k not in pool:
            cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            pool[k] = cls(host, port, timeout=self.timeout)
        return pool[k]

    def _drop_conn(self, scheme: str, host: str, port: int | None) -> None:
        pool = getattr(self._local, "pool", None) or {}
        c = pool.pop((scheme, host, port), None)
        if c is not None:
            c.close()

    def _fetch(self, url: str, headers: dict) -> tuple[int, Any, bytes]:
        """Renvoie (statut, en-têtes, corps décompressé). Lève OSError / HTTPException si le réseau échoue."""
        if not self.keep_alive:
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    status, h, body = resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as e:
                status, h, body = e.code, e.headers, e.read()
        else:
            parts = urllib.parse.urlsplit(url)
            path = parts.path + (f"?{parts.query}" if parts.query else "")
            key = (parts.scheme, parts.hostname or "", parts.port)
            for attempt in (0, 1):
                conn = self._conn(*key, fresh=attempt > 0)
                try:
                    conn.request("GET", path, headers={**headers, "Connection": "keep-alive"})
                    resp = conn.getresponse()
                    status, h, body = resp.status, resp.headers, resp.read()
                    if (h.get("Connection") or "").lower() == "close":
                        self._drop_conn(*key)
                    break
                except (http.client.RemoteDisconnected, http.client.CannotSendRequest,
                        http.client.BadStatusLine, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    # connexion gardée ouverte puis fermée par le serveur : on réessaie une fois sur une neuve
                    self._drop_conn(*key)
                    if attempt:
                        raise
                except Exception:
                    self._drop_conn(*key)
                    raise
        if (h.get("Content-Encoding") or "").lower() == "gzip":
            body = gzip.decompress(body)
        return status, h, body

    def get_json(self, url: str, params: dict[str, Any] | None = None, lane: str | None = None) -> Any:
        """lane : sous-file avec son propre limiteur (ex. "random" pour les IDs aléatoires, pour que leurs
        429 ne ralentissent pas les relevés normaux sur le même endpoint)."""
        key = endpoint_key(url)
        if lane:
            key = (key[0], f"{key[1]}@{lane}")
        if params:
            url = f"{url}?{urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})}"
        lim = self._limiter(key)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"}
        delay = 2.0
        last_err: Exception | None = None
        num = lambda v: v is not None and str(v).strip().replace(".", "", 1).isdigit()
        for _ in range(self.max_retries):
            lim.wait()
            try:
                status, h, body = self._fetch(url, headers)
            except (urllib.error.URLError, http.client.HTTPException, OSError, EOFError, zlib.error) as e:
                last_err = e
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            h = h or {}
            announced = parse_rate_header(h.get("x-ratelimit-limit"))
            if announced:
                lim.learn(announced)
            if 200 <= status < 300:
                try:
                    data = json.loads(body.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError) as e:
                    last_err = e
                    time.sleep(delay)
                    delay = min(delay * 2, 60)
                    continue
                self._count()
                lim.relax()
                return data
            last_err = RobloxAPIError(f"HTTP {status}", status)
            if status == 429 or 500 <= status < 600:
                wait = delay
                if num(h.get("Retry-After")):
                    wait = float(h["Retry-After"]) + 0.5
                elif str(h.get("x-ratelimit-remaining", "")).strip() == "0" and num(h.get("x-ratelimit-reset")):
                    wait = float(h["x-ratelimit-reset"]) + 1  # fenêtre épuisée : attendre sa fin
                # sinon (limite cachée, ex. v1/games avec des IDs aléatoires) : backoff exponentiel
                if status == 429:
                    self._count(throttled=True)
                wait = min(wait, 65)
                lim.penalize(wait)
                delay = min(delay * 2, 60)
                continue
            text = body.decode("utf-8", "replace")[:300]
            raise RobloxAPIError(f"HTTP {status} sur {url} : {text}", status)
        raise RobloxAPIError(f"Échec après {self.max_retries} essais sur {url} : {last_err}",
                             getattr(last_err, "status", None))

    def _batched(self, ids: Iterable[int], fn, errors: list[str] | None, label: str) -> list:
        out = []
        for batch in chunked(sorted(set(int(u) for u in ids)), BATCH_SIZE):
            try:
                out.extend(fn(batch))
            except RobloxAPIError as e:
                if errors is None:
                    raise
                errors.append(f"{label} (lot de {len(batch)} à partir de {batch[0]}) : {e}")
        return out

    # --------------------------------------------------------------- Explore
    def get_sorts(self, device: str = "computer", country: str = "all", max_pages: int = 3) -> list[dict]:
        sorts: list[dict] = []
        token = None
        for _ in range(max_pages):
            data = self.get_json(f"{EXPLORE_BASE}/get-sorts", {
                "sessionId": self.session_id, "device": device, "country": country, "sortsPageToken": token})
            sorts.extend(data.get("sorts", []))
            token = data.get("nextSortsPageToken")
            if not token:
                break
        return sorts

    def get_sort_content(self, sort_id: str, device: str = "computer", country: str = "all", max_pages: int = 5) -> list[dict]:
        games: list[dict] = []
        token = None
        for _ in range(max_pages):
            data = self.get_json(f"{EXPLORE_BASE}/get-sort-content", {
                "sessionId": self.session_id, "sortId": sort_id, "device": device, "country": country, "pageToken": token})
            games.extend(data.get("games", []))
            token = data.get("nextPageToken")
            if not token:
                break
        return games

    # ------------------------------------------------------------- Recherche
    def search_page(self, query: str, page_token: str | None = None) -> tuple[list[dict], str | None]:
        """Une page de résultats de recherche. Renvoie (jeux, jeton page suivante)."""
        data = self.get_json(SEARCH_URL, {
            "searchQuery": query, "sessionId": self.session_id, "pageType": "all", "pageToken": page_token})
        games = []
        for group in data.get("searchResults", []) or []:
            if group.get("contentGroupType") not in (None, "Game"):
                continue
            for c in group.get("contents", []) or []:
                if c.get("universeId"):
                    games.append(c)
        return games, data.get("nextPageToken") or None

    # ------------------------------------------------------------- Créateurs
    def creator_games(self, creator_type: str, creator_id: int, max_pages: int = 20) -> list[dict]:
        """Jeux publics d'un utilisateur ou d'un groupe."""
        if creator_type == "Group":
            urls = [f"{GAMES_V2}/groups/{creator_id}/gamesV2", f"{GAMES_V2}/groups/{creator_id}/games"]
        else:
            urls = [f"{GAMES_V2}/users/{creator_id}/games"]
        last: Exception | None = None
        for url in urls:
            try:
                out: list[dict] = []
                cursor = None
                for _ in range(max_pages):
                    data = self.get_json(url, {"accessFilter": "Public", "limit": 50, "sortOrder": "Desc", "cursor": cursor})
                    out.extend(data.get("data", []))
                    cursor = data.get("nextPageCursor")
                    if not cursor:
                        break
                return out
            except RobloxAPIError as e:
                last = e
                if e.status not in (404, 400):
                    raise
        raise last or RobloxAPIError("creator_games")

    def user_info(self, user_id: int) -> dict:
        return self.get_json(f"{USERS_BASE}/users/{int(user_id)}")

    def group_info(self, group_id: int) -> dict:
        return self.get_json(f"{GROUPS_BASE}/groups/{int(group_id)}")

    # ----------------------------------------------------------------- Games
    def get_games(self, universe_ids: Iterable[int], errors: list[str] | None = None,
                  lane: str | None = None) -> list[dict]:
        return self._batched(universe_ids, lambda b: self.get_json(
            f"{GAMES_V1}/games", {"universeIds": ",".join(map(str, b))}, lane).get("data", []), errors, "games")

    def get_votes(self, universe_ids: Iterable[int], errors: list[str] | None = None,
                  lane: str | None = None) -> dict[int, dict]:
        rows = self._batched(universe_ids, lambda b: self.get_json(
            f"{GAMES_V1}/games/votes", {"universeIds": ",".join(map(str, b))}, lane).get("data", []), errors, "votes")
        return {int(r["id"]): r for r in rows}

    def get_icons(self, universe_ids: Iterable[int], errors: list[str] | None = None,
                  lane: str | None = None) -> dict[int, str]:
        rows = self._batched(universe_ids, lambda b: self.get_json(
            f"{THUMBS_BASE}/games/icons",
            {"universeIds": ",".join(map(str, b)), "size": "150x150", "format": "Png", "isCircular": "false"},
            lane).get("data", []), errors, "icônes")
        return {int(r["targetId"]): r.get("imageUrl") for r in rows if r.get("state") == "Completed"}

    def game_thumbnails(self, universe_ids: Iterable[int], count: int = 4, size: str = "768x432",
                        errors: list[str] | None = None) -> dict[int, list[str]]:
        """Miniatures (captures d'écran de la page du jeu), jusqu'à `count` par jeu."""
        def one(b):
            return self.get_json(f"{THUMBS_BASE}/games/multiget/thumbnails", {
                "universeIds": ",".join(map(str, b)), "countPerUniverse": count, "defaults": "true",
                "size": size, "format": "Png", "isCircular": "false"}).get("data", [])
        out: dict[int, list[str]] = {}
        for r in self._batched(universe_ids, one, errors, "miniatures"):
            urls = [t.get("imageUrl") for t in (r.get("thumbnails") or [])
                    if t.get("state") == "Completed" and t.get("imageUrl")]
            out[int(r["universeId"])] = urls[:count]
        return out

    def download(self, url: str) -> bytes:
        """Télécharge une image du CDN Roblox (rbxcdn.com)."""
        host = urllib.parse.urlsplit(url).hostname or ""
        if not host.endswith("rbxcdn.com"):
            raise RobloxAPIError(f"hôte d'image inattendu : {host}")
        lim = self._limiter((host, "/img"))
        lim.wait()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read()

    def place_to_universe(self, place_id: int) -> int | None:
        data = self.get_json(f"{UNIVERSES_BASE}/places/{int(place_id)}/universe")
        uid = data.get("universeId") if isinstance(data, dict) else None
        return int(uid) if uid else None

    # -------------------------------------------------------- Enrichissement
    def game_passes(self, universe_id: int, max_pages: int = 5) -> list[dict]:
        try:
            out, token = [], None
            for _ in range(max_pages):
                data = self.get_json(f"{GAMEPASS_BASE}/universes/{universe_id}/game-passes",
                                     {"passView": "Full", "pageSize": 100, "pageToken": token})
                out.extend(data.get("gamePasses", []))
                token = data.get("nextPageToken")
                if not token:
                    break
            return [{"id": p.get("id"), "name": p.get("displayName") or p.get("name"),
                     "price": p.get("price"), "for_sale": p.get("isForSale", p.get("price") is not None),
                     "created": p.get("created")} for p in out]
        except RobloxAPIError as e:
            if e.status not in (404, 400, 403):
                raise
        out, cursor = [], None
        for _ in range(max_pages):
            data = self.get_json(f"{GAMES_V1}/games/{universe_id}/game-passes",
                                 {"limit": 100, "sortOrder": "Asc", "cursor": cursor})
            out.extend(data.get("data", []))
            cursor = data.get("nextPageCursor")
            if not cursor:
                break
        return [{"id": p.get("id"), "name": p.get("displayName") or p.get("name"), "price": p.get("price"),
                 "for_sale": p.get("price") is not None, "created": None} for p in out]

    def badges(self, universe_id: int, max_pages: int = 5) -> list[dict]:
        out, cursor = [], None
        for _ in range(max_pages):
            data = self.get_json(f"{BADGES_BASE}/universes/{universe_id}/badges",
                                 {"limit": 100, "sortOrder": "Asc", "cursor": cursor})
            out.extend(data.get("data", []))
            cursor = data.get("nextPageCursor")
            if not cursor:
                break
        res = []
        for b in out:
            st = b.get("statistics") or {}
            res.append({"id": b.get("id"), "name": b.get("name"), "enabled": b.get("enabled"),
                        "created": b.get("created"), "awarded": st.get("awardedCount"),
                        "awarded_day": st.get("pastDayAwardedCount"), "win_rate": st.get("winRatePercentage")})
        return res

    def media(self, universe_id: int) -> list[dict]:
        return self.get_json(f"{GAMES_V2}/games/{universe_id}/media").get("data", [])

    def social_links(self, universe_id: int) -> list[dict] | None:
        """Liens sociaux. Depuis fin 2026 l'endpoint exige d'être connecté (401) :
        on renvoie alors None (inconnu) et on cesse de l'appeler pour le reste de la session."""
        if self.social_disabled:
            return None
        try:
            return self.get_json(f"{GAMES_V1}/games/{universe_id}/social-links/list").get("data", [])
        except RobloxAPIError as e:
            if e.status in (401, 403):
                self.social_disabled = True
                return None
            raise
