"""Tests de bout en bout de l'API, avec un faux Discogs."""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ["SILLON_DATA_DIR"] = tempfile.mkdtemp(prefix="sillon-test-")
os.environ["SILLON_PASSWORD"] = "correct horse battery"
os.environ["SILLON_API_KEY"] = "homepage-key"
os.environ["SILLON_COOKIE_SECURE"] = "false"
os.environ["DISCOGS_TOKEN"] = "fake"
os.environ["DISCOGS_MIN_INTERVAL"] = "0"
os.environ["SILLON_REFRESH_HOUR"] = "-1"

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, services  # noqa: E402
from app.db import album_key, clean_artist  # noqa: E402
from app.discogs import discogs  # noqa: E402
from app.main import app  # noqa: E402

RELEASES = {
    1001: {
        "id": 1001, "master_id": 500, "title": "Mezzanine", "year": 1998, "country": "UK",
        "artists": [{"name": "Massive Attack", "anv": "", "join": ""}],
        "labels": [{"name": "Circa", "catno": "WBRLP4"}],
        "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP", "Album"]}],
        "identifiers": [{"type": "Barcode", "value": "724384559910"}],
        "genres": ["Electronic"], "styles": ["Trip Hop"],
        "images": [{"type": "primary", "uri": "https://img.example/1001.jpg", "uri150": "https://img.example/1001-150.jpg"}],
        "tracklist": [{"position": "A1", "title": "Angel", "duration": "6:18", "type_": "track"}],
    },
    1002: {
        "id": 1002, "master_id": 500, "title": "Mezzanine", "year": 2018, "country": "Europe",
        "artists": [{"name": "Massive Attack", "join": ""}],
        "labels": [{"name": "Virgin", "catno": "WBRLPX4"}],
        "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP", "Reissue"]}],
        "images": [],
    },
    2001: {
        "id": 2001, "master_id": 900, "title": "Moon Safari", "year": 1998, "country": "France",
        "artists": [{"name": "Air (2)", "join": ""}],
        "labels": [{"name": "Source", "catno": "7243 8 44978 1 8"}],
        "formats": [{"name": "Vinyl", "descriptions": ["LP"]}],
        "images": [],
    },
}


def search_item(rid: int, artist: str) -> dict:
    r = RELEASES[rid]
    return {
        "id": rid, "master_id": r["master_id"], "title": f"{artist} - {r['title']}", "year": str(r["year"]),
        "country": r["country"], "label": [r["labels"][0]["name"]], "catno": r["labels"][0]["catno"],
        "format": ["Vinyl", "LP"], "barcode": ["724384559910"], "thumb": "", "cover_image": "",
    }


@pytest.fixture(autouse=True)
def fake_discogs(monkeypatch):
    calls = []

    async def fake_get(path, params=None, *, allow_404=False):
        calls.append((path, params))
        if path == "/database/search":
            if params.get("barcode") == "724384559910":
                return {"results": [search_item(1001, "Massive Attack"), search_item(1002, "Massive Attack")]}
            if params.get("q", "").lower().startswith("air"):
                return {"results": [search_item(2001, "Air (2)")]}
            return {"results": []}
        if path.startswith("/releases/"):
            return RELEASES[int(path.rsplit("/", 1)[1])]
        if path.startswith("/marketplace/price_suggestions/"):
            return {"Near Mint (NM or M-)": {"currency": "EUR", "value": 41.5},
                    "Very Good Plus (VG+)": {"currency": "EUR", "value": 34.0},
                    "Very Good (VG)": {"currency": "EUR", "value": 22.0}}
        if path.startswith("/marketplace/stats/"):
            return {"lowest_price": {"currency": "EUR", "value": 29.9}, "num_for_sale": 42}
        if path == "/oauth/identity":
            return {"username": "maxsandman"}
        if path.endswith("/collection/folders/0/releases"):
            return {"pagination": {"pages": 1, "items": 2}, "releases": [
                {"basic_information": {"id": 2001, "master_id": 900, "title": "Moon Safari", "year": 1998,
                                       "artists": [{"name": "Air (2)"}], "labels": [{"name": "Source", "catno": "X"}],
                                       "formats": [{"name": "Vinyl"}], "cover_image": ""}},
                {"basic_information": {"id": 1001, "master_id": 500, "title": "Mezzanine", "year": 1998,
                                       "artists": [{"name": "Massive Attack"}], "labels": [], "formats": [], "cover_image": ""}},
            ]}
        if path.endswith("/wants"):
            return {"pagination": {"pages": 1, "items": 0}, "wants": []}
        raise AssertionError(f"Appel Discogs inattendu : {path}")

    async def fake_download(url):
        return b"\xff\xd8\xff fake jpeg"

    monkeypatch.setattr(discogs, "get", fake_get)
    monkeypatch.setattr(discogs, "download", fake_download)
    auth._fails.clear()
    return calls


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def logged(client):
    r = client.post("/api/auth/login", json={"password": "correct horse battery"})
    assert r.status_code == 200
    return client


def test_helpers():
    assert clean_artist("Air (2)") == "Air"
    assert clean_artist("Gainsbourg*") == "Gainsbourg"
    assert album_key("The Beatles", "Abbey Road (Remastered)") == album_key("Beatles", "Abbey road")


def test_auth_required(client):
    assert client.get("/api/records").status_code == 401
    assert client.get("/api/auth/me").json()["authenticated"] is False


def test_wrong_password_rate_limited(client):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "correct horse battery"}).status_code == 429


def test_stats_with_api_key(client):
    assert client.get("/api/stats").status_code == 401
    assert client.get("/api/stats", headers={"X-API-Key": "bad"}).status_code == 401
    r = client.get("/api/stats", headers={"X-API-Key": "homepage-key"})
    assert r.status_code == 200 and "owned" in r.json()


def test_scan_add_and_verdict_flow(logged):
    # 1. Scan : rien dans la collection
    data = logged.get("/api/search", params={"barcode": "7243 8455 9910"}).json()
    assert data["verdict"]["mine"] is None
    assert [r["release_id"] for r in data["results"]] == [1001, 1002]
    assert data["results"][0]["artist"] == "Massive Attack"
    # UPC-A lu en EAN-13 (zéro devant) : retrouvé quand même
    assert len(logged.get("/api/search", params={"barcode": "0724384559910"}).json()["results"]) == 2

    # 2. Ajout du pressage 1001 avec prix et état
    rec = logged.post("/api/records", json={
        "release_id": 1001, "status": "owned", "purchase_price": "18,50",
        "media_condition": "VG+", "sleeve_condition": "VG", "purchase_place": "Disquaire",
    }).json()
    assert rec["purchase_price"] == 18.5
    assert rec["cote_value"] == 34.0  # prix suggéré VG+
    assert rec["cote_lowest"] == 29.9
    assert rec["cover"] == "1001.jpg"
    assert rec["format"].startswith("2× Vinyl")
    assert len(rec["price_history"]) == 1

    # 3. Nouveau scan : même pressage / autre pressage du même album
    data = logged.get("/api/search", params={"barcode": "724384559910"}).json()
    assert data["verdict"]["mine"] == "exact"
    assert data["results"][1]["mine"] == "album"

    # 4. Changer l'état recalcule la cote sans rappeler Discogs
    rec = logged.patch(f"/api/records/{rec['id']}", json={"media_condition": "NM"}).json()
    assert rec["cote_value"] == 41.5

    # 5. Bilan
    s = logged.get("/api/stats").json()
    assert s["owned"] == 1 and s["value"] == 41.5 and s["paid"] == 18.5 and s["gain"] == 23.0

    # 6. Pochette servie
    assert logged.get(f"/covers/{rec['cover']}").status_code == 200
    assert logged.get("/covers/..%2Fsillon.db").status_code == 404


def test_wish_then_buy(logged):
    data = logged.get("/api/search", params={"q": "air moon safari"}).json()
    assert data["results"][0]["artist"] == "Air"
    wish = logged.post("/api/records", json={"release_id": 2001, "status": "wish", "wish_priority": 3, "wish_max_price": 25}).json()
    assert wish["status"] == "wish" and wish["wish_priority"] == 3

    data = logged.get("/api/search", params={"q": "air"}).json()
    assert data["verdict"]["mine"] == "wish"

    # Acheter le même disque : l'envie disparaît, un seul enregistrement « possédé »
    logged.post("/api/records", json={"release_id": 2001, "status": "owned", "purchase_price": 20})
    recs = [r for r in logged.get("/api/records").json() if r["discogs_release_id"] == 2001]
    assert [r["status"] for r in recs] == ["owned"]


def test_manual_edit_delete(logged):
    rec = logged.post("/api/records/manual", json={"artist": "Inconnu", "title": "Pressage local", "status": "owned"}).json()
    assert rec["discogs_release_id"] is None
    rec = logged.patch(f"/api/records/{rec['id']}", json={"title": "Pressage local (bootleg)"}).json()
    assert rec["title"] == "Pressage local (bootleg)"
    assert logged.patch(f"/api/records/{rec['id']}", json={"media_condition": "XX"}).status_code == 400
    assert logged.delete(f"/api/records/{rec['id']}").json() == {"ok": True}
    assert logged.get(f"/api/records/{rec['id']}").status_code == 404


def test_import_collection(logged):
    import asyncio

    services.import_state["running"] = False
    asyncio.run(services.run_import("collection"))
    st = logged.get("/api/import").json()
    assert st["error"] is None
    assert st["done"] == 2


def test_passkey_options(logged):
    opts = logged.post("/api/auth/passkey/register/options").json()
    assert opts["options"]["rp"]["id"] == "localhost"
    assert opts["options"]["authenticatorSelection"]["residentKey"] == "required"
    login = logged.post("/api/auth/passkey/login/options").json()
    assert login["challenge_id"] and login["options"]["challenge"]
    bad = logged.post("/api/auth/passkey/login/verify", json={"challenge_id": login["challenge_id"], "credential": {"id": "nope"}})
    assert bad.status_code == 401


def test_export_csv(logged):
    r = logged.get("/api/export.csv")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Statut;Artiste;Titre")
    assert "Massive Attack;Mezzanine" in text


def test_logout(logged):
    assert logged.post("/api/auth/logout").status_code == 200
    assert logged.get("/api/records").status_code == 401
