"""Client minimal de l'API Discogs (token personnel, limite de débit respectée)."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from .config import settings
from .db import clean_artist

USER_AGENT = "Sillon/1.0 +https://github.com/MaxSandman/homelab"

# Grades Goldmine : code court -> libellé utilisé par Discogs
GRADES: list[tuple[str, str]] = [
    ("M", "Mint (M)"),
    ("NM", "Near Mint (NM or M-)"),
    ("VG+", "Very Good Plus (VG+)"),
    ("VG", "Very Good (VG)"),
    ("G+", "Good Plus (G+)"),
    ("G", "Good (G)"),
    ("F", "Fair (F)"),
    ("P", "Poor (P)"),
]
GRADE_CODES = [g[0] for g in GRADES]
_GRADE_BY_LABEL = {label: code for code, label in GRADES}


class DiscogsError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


class Discogs:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=15,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def configured(self) -> bool:
        return bool(settings.discogs_token)

    async def _throttle(self) -> None:
        async with self._lock:
            wait = settings.discogs_min_interval - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()

    async def get(self, path: str, params: dict[str, Any] | None = None, *, allow_404: bool = False) -> Any:
        if not self.configured:
            raise DiscogsError("Le token Discogs n'est pas configuré (DISCOGS_TOKEN).", 503)
        headers = {"Authorization": f"Discogs token={settings.discogs_token}"}
        for attempt in range(3):
            await self._throttle()
            try:
                resp = await self._http().get(f"{settings.discogs_base}{path}", params=params, headers=headers)
            except httpx.HTTPError as exc:
                raise DiscogsError(f"Discogs injoignable : {exc.__class__.__name__}") from exc
            if resp.status_code == 429 and attempt < 2:
                await asyncio.sleep(5 * (attempt + 1))
                continue
            if resp.status_code == 404 and allow_404:
                return None
            if resp.status_code == 401:
                raise DiscogsError("Token Discogs refusé.", 502)
            if resp.status_code >= 400:
                raise DiscogsError(f"Erreur Discogs ({resp.status_code}).", 502)
            return resp.json()
        raise DiscogsError("Discogs limite les requêtes, réessaie dans une minute.", 503)

    async def download(self, url: str) -> bytes | None:
        try:
            resp = await self._http().get(url)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
            return None
        return resp.content

    # --- recherche -------------------------------------------------------
    async def search(self, *, barcode: str | None = None, q: str | None = None,
                     catno: str | None = None, per_page: int = 25) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"type": "release", "per_page": per_page}
        if barcode:
            params["barcode"] = barcode
        if catno:
            params["catno"] = catno
        if q:
            params["q"] = q
        data = await self.get("/database/search", params)
        results = [normalize_search_result(r) for r in (data or {}).get("results", [])]
        if q and not barcode and not catno:
            # Pour une recherche texte, on privilégie les vinyles
            vinyl = [r for r in results if "vinyl" in (r.get("format") or "").lower()]
            results = vinyl + [r for r in results if r not in vinyl]
        return results

    async def release(self, release_id: int) -> dict[str, Any]:
        data = await self.get(f"/releases/{int(release_id)}", {"curr_abbr": settings.currency})
        return normalize_release(data)

    async def price_suggestions(self, release_id: int) -> dict[str, float]:
        """Prix suggérés par état. Nécessite d'avoir rempli ses paramètres vendeur Discogs."""
        try:
            data = await self.get(f"/marketplace/price_suggestions/{int(release_id)}", allow_404=True)
        except DiscogsError:
            return {}
        out: dict[str, float] = {}
        for label, val in (data or {}).items():
            code = _GRADE_BY_LABEL.get(label)
            if code and isinstance(val, dict) and val.get("value") is not None:
                out[code] = round(float(val["value"]), 2)
        return out

    async def stats(self, release_id: int) -> dict[str, Any]:
        data = await self.get(f"/marketplace/stats/{int(release_id)}", {"curr_abbr": settings.currency}, allow_404=True)
        data = data or {}
        lowest = data.get("lowest_price") or {}
        return {
            "lowest": round(float(lowest["value"]), 2) if lowest.get("value") is not None else None,
            "for_sale": data.get("num_for_sale"),
        }

    async def identity(self) -> str:
        data = await self.get("/oauth/identity")
        return data["username"]

    async def collection_page(self, username: str, page: int) -> dict[str, Any]:
        return await self.get(f"/users/{username}/collection/folders/0/releases",
                              {"page": page, "per_page": 100})

    async def wants_page(self, username: str, page: int) -> dict[str, Any]:
        return await self.get(f"/users/{username}/wants", {"page": page, "per_page": 100})


def _split_title(full: str) -> tuple[str, str]:
    if " - " in full:
        artist, title = full.split(" - ", 1)
        return clean_artist(artist), title.strip()
    return "", full.strip()


def _first(values: Any) -> str | None:
    if isinstance(values, list) and values:
        return str(values[0])
    return None


def normalize_search_result(r: dict[str, Any]) -> dict[str, Any]:
    artist, title = _split_title(r.get("title", ""))
    year = r.get("year")
    return {
        "release_id": r.get("id"),
        "master_id": r.get("master_id") or None,
        "artist": artist,
        "title": title,
        "year": int(year) if str(year or "").isdigit() else None,
        "country": r.get("country"),
        "label": _first(r.get("label")),
        "catno": r.get("catno"),
        "format": ", ".join(dict.fromkeys(r.get("format") or [])),
        "barcode": _first(r.get("barcode")),
        "thumb": r.get("thumb") or None,
        "cover_image": r.get("cover_image") or None,
    }


def _join_artists(artists: list[dict[str, Any]]) -> str:
    parts = []
    for a in artists or []:
        name = clean_artist(a.get("anv") or a.get("name") or "")
        parts.append(name)
        join = (a.get("join") or "").strip()
        if join and join != ",":
            parts.append(join)
        elif join == ",":
            parts[-1] += ","
    return " ".join(p for p in parts if p).strip().rstrip(",")


def _format_str(formats: list[dict[str, Any]]) -> str:
    out = []
    for f in formats or []:
        bits = [f.get("name") or ""]
        bits += f.get("descriptions") or []
        if f.get("text"):
            bits.append(f["text"])
        qty = f.get("qty")
        prefix = f"{qty}× " if qty and str(qty) not in ("1", "") else ""
        out.append(prefix + ", ".join(b for b in bits if b))
    return " + ".join(out)


def normalize_release(d: dict[str, Any]) -> dict[str, Any]:
    labels = d.get("labels") or []
    images = d.get("images") or []
    primary = next((i for i in images if i.get("type") == "primary"), images[0] if images else {})
    barcode = next((i.get("value") for i in d.get("identifiers") or [] if i.get("type") == "Barcode"), None)
    return {
        "release_id": d.get("id"),
        "master_id": d.get("master_id") or None,
        "artist": _join_artists(d.get("artists") or []),
        "title": d.get("title") or "",
        "year": d.get("year") or None,
        "country": d.get("country"),
        "label": labels[0].get("name") if labels else None,
        "catno": labels[0].get("catno") if labels else None,
        "format": _format_str(d.get("formats") or []),
        "barcode": barcode,
        "genres": d.get("genres") or [],
        "styles": d.get("styles") or [],
        "cover_image": primary.get("uri") or d.get("thumb") or None,
        "thumb": primary.get("uri150") or d.get("thumb") or None,
        "tracklist": [
            {"position": t.get("position"), "title": t.get("title"), "duration": t.get("duration")}
            for t in d.get("tracklist") or [] if t.get("type_", "track") == "track"
        ],
        "lowest_price": d.get("lowest_price"),
        "num_for_sale": d.get("num_for_sale"),
        "uri": d.get("uri"),
    }


def normalize_basic_information(b: dict[str, Any]) -> dict[str, Any]:
    """Format des éléments de collection / wantlist Discogs."""
    labels = b.get("labels") or []
    return {
        "release_id": b.get("id"),
        "master_id": b.get("master_id") or None,
        "artist": _join_artists(b.get("artists") or []),
        "title": b.get("title") or "",
        "year": b.get("year") or None,
        "country": None,
        "label": labels[0].get("name") if labels else None,
        "catno": labels[0].get("catno") if labels else None,
        "format": _format_str(b.get("formats") or []),
        "barcode": None,
        "genres": b.get("genres") or [],
        "styles": b.get("styles") or [],
        "cover_image": b.get("cover_image") or None,
        "thumb": b.get("thumb") or None,
    }


discogs = Discogs()
