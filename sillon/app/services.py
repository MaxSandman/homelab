"""Logique métier : disques, verdict « je l'ai ? », cotes, import Discogs."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

from . import db
from .config import settings
from .discogs import GRADE_CODES, DiscogsError, discogs, normalize_basic_information

log = logging.getLogger("sillon")

EDITABLE = {
    "status", "artist", "title", "year", "country", "label", "catno", "format", "notes",
    "purchase_price", "purchase_date", "purchase_place", "media_condition",
    "sleeve_condition", "wish_priority", "wish_max_price",
}


# --- lecture ----------------------------------------------------------------
def list_records(status: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM records"
    args: list[Any] = []
    where = []
    if status:
        where.append("status = ?")
        args.append(status)
    if q:
        like = f"%{q.strip()}%"
        where.append("(artist LIKE ? OR title LIKE ? OR label LIKE ? OR catno LIKE ?)")
        args += [like] * 4
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY artist COLLATE NOCASE, year, title COLLATE NOCASE"
    with db.connect() as conn:
        return [db.row_to_record(r) for r in conn.execute(sql, args).fetchall()]


def get_record(record_id: int) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
        if not row:
            return None
        rec = db.row_to_record(row)
        rec["price_history"] = [
            dict(r) for r in conn.execute(
                "SELECT day, value, lowest FROM price_history WHERE record_id = ? ORDER BY day", (record_id,)
            ).fetchall()
        ]
    return rec


# --- verdict ----------------------------------------------------------------
_RANK = {"exact": 3, "album": 2, "wish": 1, None: 0}


def _index() -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, status, discogs_release_id, discogs_master_id, album_key FROM records"
        ).fetchall()]


def match(candidate: dict[str, Any], index: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compare un disque (résultat Discogs) avec la collection et la wishlist."""
    index = _index() if index is None else index
    key = db.album_key(candidate.get("artist", ""), candidate.get("title", ""))
    rid, mid = candidate.get("release_id"), candidate.get("master_id")
    best: dict[str, Any] = {"mine": None, "record_id": None}
    for r in index:
        same_release = rid is not None and r["discogs_release_id"] == rid
        same_album = same_release or (mid and r["discogs_master_id"] == mid) or r["album_key"] == key
        if not same_album:
            continue
        if r["status"] == "owned":
            mine = "exact" if same_release else "album"
        else:
            mine = "wish"
        if _RANK[mine] > _RANK[best["mine"]]:
            best = {"mine": mine, "record_id": r["id"]}
    return best


def annotate(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    index = _index()
    overall: dict[str, Any] = {"mine": None, "record_id": None}
    for c in candidates:
        c.update(match(c, index))
        if _RANK[c["mine"]] > _RANK[overall["mine"]]:
            overall = {"mine": c["mine"], "record_id": c["record_id"]}
    if overall["record_id"]:
        rec = get_record(overall["record_id"])
        overall["record"] = rec
    return {"verdict": overall, "results": candidates}


# --- écriture ---------------------------------------------------------------
async def _store_cover(release_id: int | None, url: str | None) -> str | None:
    if not url or not release_id:
        return None
    filename = f"{int(release_id)}.jpg"
    path = settings.covers_dir / filename
    if path.exists():
        return filename
    content = await discogs.download(url)
    if not content:
        return None
    path.write_bytes(content)
    return filename


def _clean_fields(fields: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in fields.items() if k in EDITABLE}
    for k in ("purchase_price", "wish_max_price"):
        if k in out and out[k] in ("", None):
            out[k] = None
        elif k in out:
            out[k] = round(float(str(out[k]).replace(",", ".")), 2)
    for k in ("media_condition", "sleeve_condition"):
        if out.get(k) and out[k] not in GRADE_CODES:
            raise ValueError(f"État inconnu : {out[k]}")
        if k in out and not out[k]:
            out[k] = None
    if "status" in out and out["status"] not in ("owned", "wish"):
        raise ValueError("Statut inconnu")
    if "wish_priority" in out and out["wish_priority"] not in (None, ""):
        out["wish_priority"] = max(1, min(3, int(out["wish_priority"])))
    return out


def insert_record(info: dict[str, Any], fields: dict[str, Any], cover: str | None) -> int:
    values = {
        "status": fields.get("status", "owned"),
        "discogs_release_id": info.get("release_id"),
        "discogs_master_id": info.get("master_id"),
        "artist": info.get("artist") or "Artiste inconnu",
        "title": info.get("title") or "Sans titre",
        "year": info.get("year"),
        "country": info.get("country"),
        "label": info.get("label"),
        "catno": info.get("catno"),
        "format": info.get("format"),
        "barcode": info.get("barcode"),
        "genres": json.dumps(info.get("genres") or []),
        "styles": json.dumps(info.get("styles") or []),
        "cover": cover,
        "cover_url": info.get("cover_image") or info.get("thumb"),
    }
    values.update(_clean_fields(fields))
    values["album_key"] = db.album_key(values["artist"], values["title"])
    stamp = db.now_iso()
    values["created_at"] = values["updated_at"] = stamp
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    with db.connect() as conn:
        cur = conn.execute(f"INSERT INTO records ({cols}) VALUES ({marks})", list(values.values()))
        return int(cur.lastrowid)


async def add_from_discogs(release_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    info = await discogs.release(release_id)
    cover = await _store_cover(info["release_id"], info.get("cover_image"))
    _clean_fields(fields)  # validation avant écriture
    # Un disque de la wishlist qu'on achète passe en « possédé » au lieu d'être dupliqué
    if fields.get("status", "owned") == "owned":
        verdict = match(info)
        if verdict["mine"] == "wish" and verdict["record_id"]:
            await remove_wish(verdict["record_id"])
    record_id = insert_record(info, fields, cover)
    try:
        await refresh_cote(record_id)
    except DiscogsError as exc:
        log.warning("Cote indisponible pour %s : %s", record_id, exc.message)
    return get_record(record_id)


async def remove_wish(record_id: int) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM records WHERE id = ? AND status = 'wish'", (record_id,))


def update_record(record_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    clean = _clean_fields(fields)
    if not clean:
        return get_record(record_id)
    if "artist" in clean or "title" in clean:
        cur = get_record(record_id)
        if not cur:
            return None
        clean["album_key"] = db.album_key(clean.get("artist", cur["artist"]), clean.get("title", cur["title"]))
    clean["updated_at"] = db.now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    with db.connect() as conn:
        conn.execute(f"UPDATE records SET {sets} WHERE id = ?", [*clean.values(), record_id])
    rec = get_record(record_id)
    if rec and ("media_condition" in clean):
        _apply_cote(record_id, rec.get("price_suggestions") or {}, rec.get("cote_lowest"), rec.get("cote_for_sale"))
        rec = get_record(record_id)
    return rec


def delete_record(record_id: int) -> bool:
    with db.connect() as conn:
        row = conn.execute("SELECT cover FROM records WHERE id = ?", (record_id,)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM records WHERE id = ?", (record_id,))
        still_used = row["cover"] and conn.execute(
            "SELECT 1 FROM records WHERE cover = ?", (row["cover"],)
        ).fetchone()
    if row["cover"] and not still_used:
        (settings.covers_dir / row["cover"]).unlink(missing_ok=True)
    return True


# --- cotes ------------------------------------------------------------------
def cote_for(suggestions: dict[str, float], condition: str | None) -> float | None:
    if not suggestions:
        return None
    return suggestions.get(condition or "VG+") or suggestions.get("VG+") or suggestions.get("NM")


def _apply_cote(record_id: int, suggestions: dict[str, float], lowest: float | None, for_sale: int | None) -> None:
    with db.connect() as conn:
        row = conn.execute("SELECT media_condition FROM records WHERE id = ?", (record_id,)).fetchone()
        if not row:
            return
        value = cote_for(suggestions, row["media_condition"])
        if value is None:
            value = lowest
        conn.execute(
            """UPDATE records SET price_suggestions = ?, cote_value = ?, cote_lowest = ?, cote_for_sale = ?,
               cote_currency = ?, cote_updated_at = ? WHERE id = ?""",
            (json.dumps(suggestions), value, lowest, for_sale, settings.currency, db.now_iso(), record_id),
        )
        conn.execute(
            """INSERT INTO price_history(record_id, day, value, lowest) VALUES(?, ?, ?, ?)
               ON CONFLICT(record_id, day) DO UPDATE SET value = excluded.value, lowest = excluded.lowest""",
            (record_id, date.today().isoformat(), value, lowest),
        )


async def refresh_cote(record_id: int) -> dict[str, Any] | None:
    rec = get_record(record_id)
    if not rec or not rec.get("discogs_release_id"):
        return rec
    rid = rec["discogs_release_id"]
    suggestions = await discogs.price_suggestions(rid)
    stats = await discogs.stats(rid)
    _apply_cote(record_id, suggestions, stats["lowest"], stats["for_sale"])
    return get_record(record_id)


async def release_prices(release_id: int) -> dict[str, Any]:
    suggestions = await discogs.price_suggestions(release_id)
    stats = await discogs.stats(release_id)
    return {"suggestions": suggestions, **stats, "currency": settings.currency}


async def refresh_all(only_stale: bool = False) -> int:
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id, cote_updated_at FROM records WHERE discogs_release_id IS NOT NULL"
        ).fetchall() if not only_stale or not r["cote_updated_at"]]
    done = 0
    for rid in ids:
        try:
            await refresh_cote(rid)
            done += 1
        except DiscogsError as exc:
            log.warning("Cote non mise à jour (%s) : %s", rid, exc.message)
            if exc.status == 503:
                break
    db.set_meta("last_refresh", db.now_iso())
    return done


async def nightly_loop() -> None:
    if settings.refresh_hour < 0:
        return
    while True:
        now = datetime.now()
        target = now.replace(hour=settings.refresh_hour, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        if discogs.configured:
            try:
                n = await refresh_all()
                log.info("Cotes mises à jour : %s disques", n)
            except Exception:  # la boucle ne doit jamais mourir
                log.exception("Échec de la mise à jour nocturne")


# --- statistiques -----------------------------------------------------------
def stats() -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute(
            """SELECT
                 SUM(status = 'owned') AS owned,
                 SUM(status = 'wish') AS wish,
                 ROUND(COALESCE(SUM(CASE WHEN status = 'owned' THEN purchase_price END), 0), 2) AS paid,
                 ROUND(COALESCE(SUM(CASE WHEN status = 'owned' THEN cote_value END), 0), 2) AS value,
                 ROUND(COALESCE(SUM(CASE WHEN status = 'owned' AND purchase_price IS NOT NULL
                                    THEN cote_value - purchase_price END), 0), 2) AS gain,
                 SUM(status = 'owned' AND purchase_price IS NOT NULL) AS priced
               FROM records"""
        ).fetchone()
        top = [db.row_to_record(r) for r in conn.execute(
            """SELECT * FROM records WHERE status = 'owned' AND cote_value IS NOT NULL
               ORDER BY cote_value DESC LIMIT 5"""
        ).fetchall()]
    out = {k: (row[k] or 0) for k in row.keys()}
    out["currency"] = settings.currency
    out["top"] = top
    out["last_refresh"] = db.get_meta("last_refresh")
    return out


# --- export -----------------------------------------------------------------
EXPORT_COLUMNS = [
    ("status", "Statut"), ("artist", "Artiste"), ("title", "Titre"), ("year", "Année"), ("country", "Pays"),
    ("label", "Label"), ("catno", "N° catalogue"), ("format", "Format"), ("barcode", "Code-barres"),
    ("media_condition", "État disque"), ("sleeve_condition", "État pochette"), ("purchase_price", "Prix payé"),
    ("purchase_date", "Date d'achat"), ("purchase_place", "Lieu d'achat"), ("cote_value", "Cote"),
    ("cote_lowest", "Plus bas en vente"), ("cote_updated_at", "Cote mise à jour"), ("wish_priority", "Priorité envie"),
    ("wish_max_price", "Prix max envie"), ("notes", "Notes"), ("discogs_release_id", "ID Discogs"),
    ("created_at", "Ajouté le"),
]


def export_csv() -> str:
    """CSV séparé par des points-virgules (Excel en français), avec BOM pour les accents."""
    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([label for _, label in EXPORT_COLUMNS])
    labels = {"owned": "Possédé", "wish": "Envie"}
    for rec in list_records():
        row = []
        for key, _ in EXPORT_COLUMNS:
            val = rec.get(key)
            if key == "status":
                val = labels.get(val, val)
            elif isinstance(val, float):
                val = f"{val:.2f}".replace(".", ",")
            row.append("" if val is None else val)
        writer.writerow(row)
    return "\ufeff" + buf.getvalue()


# --- import Discogs ---------------------------------------------------------
import_state: dict[str, Any] = {"running": False, "done": 0, "added": 0, "skipped": 0, "error": None, "kind": None}


async def run_import(kind: str) -> None:
    """Importe la collection (kind='collection') ou la wantlist (kind='wantlist') Discogs."""
    import_state.update(running=True, done=0, added=0, skipped=0, error=None, kind=kind, total=None)
    status = "owned" if kind == "collection" else "wish"
    try:
        username = await discogs.identity()
        page, pages = 1, 1
        while page <= pages:
            data = await (discogs.collection_page if kind == "collection" else discogs.wants_page)(username, page)
            pages = (data.get("pagination") or {}).get("pages", 1)
            import_state["total"] = (data.get("pagination") or {}).get("items")
            items = data.get("releases") if kind == "collection" else data.get("wants")
            for item in items or []:
                info = normalize_basic_information(item.get("basic_information") or {})
                import_state["done"] += 1
                if _exists(info["release_id"], status):
                    import_state["skipped"] += 1
                    continue
                cover = await _store_cover(info["release_id"], info.get("cover_image"))
                insert_record(info, {"status": status}, cover)
                import_state["added"] += 1
            page += 1
        if status == "owned":
            await refresh_all(only_stale=True)
    except DiscogsError as exc:
        import_state["error"] = exc.message
    except Exception as exc:  # pragma: no cover
        log.exception("Import échoué")
        import_state["error"] = str(exc)
    finally:
        import_state["running"] = False


def _exists(release_id: int | None, status: str) -> bool:
    if release_id is None:
        return False
    with db.connect() as conn:
        return conn.execute(
            "SELECT 1 FROM records WHERE discogs_release_id = ? AND status = ?", (release_id, status)
        ).fetchone() is not None
