"""Accès SQLite : schéma, connexion et petits utilitaires."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL CHECK (status IN ('owned', 'wish')),
    discogs_release_id INTEGER,
    discogs_master_id INTEGER,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album_key TEXT NOT NULL,
    year INTEGER,
    country TEXT,
    label TEXT,
    catno TEXT,
    format TEXT,
    barcode TEXT,
    genres TEXT,
    styles TEXT,
    cover TEXT,
    cover_url TEXT,
    notes TEXT,
    purchase_price REAL,
    purchase_date TEXT,
    purchase_place TEXT,
    media_condition TEXT,
    sleeve_condition TEXT,
    wish_priority INTEGER,
    wish_max_price REAL,
    price_suggestions TEXT,
    cote_value REAL,
    cote_lowest REAL,
    cote_for_sale INTEGER,
    cote_currency TEXT,
    cote_updated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_status ON records(status);
CREATE INDEX IF NOT EXISTS idx_records_release ON records(discogs_release_id);
CREATE INDEX IF NOT EXISTS idx_records_master ON records(discogs_master_id);
CREATE INDEX IF NOT EXISTS idx_records_album ON records(album_key);

CREATE TABLE IF NOT EXISTS price_history (
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    value REAL,
    lowest REAL,
    PRIMARY KEY (record_id, day)
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    label TEXT
);

CREATE TABLE IF NOT EXISTS passkeys (
    credential_id TEXT PRIMARY KEY,
    public_key BLOB NOT NULL,
    sign_count INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_used TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

RECORD_FIELDS = [
    "status", "discogs_release_id", "discogs_master_id", "artist", "title", "album_key",
    "year", "country", "label", "catno", "format", "barcode", "genres", "styles", "cover",
    "cover_url", "notes", "purchase_price", "purchase_date", "purchase_place",
    "media_condition", "sleeve_condition", "wish_priority", "wish_max_price",
    "price_suggestions", "cote_value", "cote_lowest", "cote_for_sale", "cote_currency",
    "cote_updated_at",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def init_db() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.covers_dir.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(settings.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_meta(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(key: str, value: str | None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def row_to_record(row: sqlite3.Row) -> dict[str, Any]:
    rec = dict(row)
    for key in ("genres", "styles", "price_suggestions"):
        if rec.get(key):
            try:
                rec[key] = json.loads(rec[key])
            except ValueError:
                rec[key] = None
    rec["cover_src"] = f"/covers/{rec['cover']}" if rec.get("cover") else rec.get("cover_url")
    return rec


_DISAMBIG = re.compile(r"\s*\(\d+\)$")
_PARENS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def clean_artist(name: str) -> str:
    """'Air (2)' -> 'Air', 'Gainsbourg*' -> 'Gainsbourg' (conventions Discogs)."""
    return _DISAMBIG.sub("", (name or "").strip()).rstrip("*").strip()


def album_key(artist: str, title: str) -> str:
    """Clé « album » tolérante pour comparer deux disques sans master Discogs."""

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
        s = _PARENS.sub("", s)
        s = re.sub(r"^the\s+", "", s.strip())
        return _NON_ALNUM.sub("", s)

    return f"{norm(clean_artist(artist))}|{norm(title)}"
