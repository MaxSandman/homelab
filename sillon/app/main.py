"""Sillon : gestionnaire de vinyles auto-hébergé."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, Response as RawResponse
from fastapi.staticfiles import StaticFiles

from . import auth, services
from .config import settings
from .db import init_db
from .discogs import GRADES, DiscogsError, discogs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(services.nightly_loop())
    yield
    task.cancel()
    await discogs.close()


app = FastAPI(title="Sillon", lifespan=lifespan, docs_url=None, redoc_url=None)

CSP = (
    "default-src 'self'; img-src 'self' https: data: blob:; media-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(DiscogsError)
async def discogs_error(_: Request, exc: DiscogsError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


user = Depends(auth.require_user)
_tasks: set[asyncio.Task] = set()


def spawn(coro) -> None:
    """Lance une tâche de fond en gardant une référence (sinon elle peut être collectée)."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# --- pages et fichiers ------------------------------------------------------
@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/covers/{name}", include_in_schema=False, dependencies=[user])
def cover(name: str) -> FileResponse:
    path = (settings.covers_dir / name).resolve()
    if path.parent != settings.covers_dir.resolve() or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=2592000"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


# --- authentification -------------------------------------------------------
@app.get("/api/auth/me")
def me(request: Request) -> dict[str, Any]:
    return {
        "authenticated": auth.session_valid(request),
        "password_enabled": bool(settings.password),
        "passkeys": len(auth.list_passkeys()),
        "discogs": discogs.configured,
        "currency": settings.currency,
    }


@app.post("/api/auth/login")
def login(request: Request, response: Response, payload: dict[str, Any] = Body(...)) -> dict[str, bool]:
    auth.check_rate(request)
    if not auth.check_password(str(payload.get("password", ""))):
        auth.record_failure(request)
        raise HTTPException(401, "Mot de passe incorrect.")
    auth.create_session(response, request.headers.get("user-agent"))
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    auth.destroy_session(request, response)
    return {"ok": True}


@app.post("/api/auth/passkey/login/options")
def passkey_login_options(request: Request) -> dict[str, Any]:
    auth.check_rate(request)
    return auth.authentication_options()


@app.post("/api/auth/passkey/login/verify")
def passkey_login_verify(request: Request, response: Response, payload: dict[str, Any] = Body(...)) -> dict[str, bool]:
    auth.check_rate(request)
    try:
        auth.authenticate(payload.get("challenge_id", ""), payload.get("credential") or {})
    except HTTPException:
        auth.record_failure(request)
        raise
    auth.create_session(response, request.headers.get("user-agent"))
    return {"ok": True}


@app.post("/api/auth/passkey/register/options", dependencies=[user])
def passkey_register_options() -> dict[str, Any]:
    return auth.registration_options()


@app.post("/api/auth/passkey/register/verify", dependencies=[user])
def passkey_register_verify(payload: dict[str, Any] = Body(...)) -> dict[str, bool]:
    auth.register(payload.get("challenge_id", ""), payload.get("credential") or {}, str(payload.get("name") or ""))
    return {"ok": True}


@app.get("/api/auth/passkeys", dependencies=[user])
def passkeys() -> list[dict[str, Any]]:
    return auth.list_passkeys()


@app.delete("/api/auth/passkeys/{credential_id}", dependencies=[user])
def passkey_delete(credential_id: str) -> dict[str, bool]:
    auth.delete_passkey(credential_id)
    return {"ok": True}


# --- disques ----------------------------------------------------------------
@app.get("/api/grades")
def grades() -> list[dict[str, str]]:
    return [{"code": c, "label": label} for c, label in GRADES]


@app.get("/api/records", dependencies=[user])
def records(status: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    return services.list_records(status, q)


@app.post("/api/records", dependencies=[user])
async def add_record(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    release_id = payload.pop("release_id", None)
    if not release_id:
        raise HTTPException(400, "release_id manquant")
    return await services.add_from_discogs(int(release_id), payload)


@app.post("/api/records/manual", dependencies=[user])
def add_manual(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    artist, title = str(payload.get("artist") or "").strip(), str(payload.get("title") or "").strip()
    if not artist or not title:
        raise HTTPException(400, "Artiste et titre obligatoires.")
    info = {"artist": artist, "title": title}
    fields = {k: v for k, v in payload.items() if k not in ("artist", "title")}
    return services.get_record(services.insert_record(info, fields, None))


@app.get("/api/records/{record_id}", dependencies=[user])
def record(record_id: int) -> dict[str, Any]:
    rec = services.get_record(record_id)
    if not rec:
        raise HTTPException(404, "Disque introuvable")
    return rec


@app.patch("/api/records/{record_id}", dependencies=[user])
async def edit_record(record_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    before = services.get_record(record_id)
    if not before:
        raise HTTPException(404, "Disque introuvable")
    rec = services.update_record(record_id, payload)
    if before["status"] == "wish" and rec["status"] == "owned" and rec.get("discogs_release_id"):
        try:
            rec = await services.refresh_cote(record_id)
        except DiscogsError:
            pass
    return rec


@app.delete("/api/records/{record_id}", dependencies=[user])
def remove_record(record_id: int) -> dict[str, bool]:
    if not services.delete_record(record_id):
        raise HTTPException(404, "Disque introuvable")
    return {"ok": True}


@app.post("/api/records/{record_id}/refresh", dependencies=[user])
async def refresh_record(record_id: int) -> dict[str, Any]:
    rec = await services.refresh_cote(record_id)
    if not rec:
        raise HTTPException(404, "Disque introuvable")
    return rec


# --- Discogs ----------------------------------------------------------------
@app.get("/api/search", dependencies=[user])
async def search(barcode: str | None = None, q: str | None = None, catno: str | None = None) -> dict[str, Any]:
    barcode = "".join(ch for ch in (barcode or "") if ch.isdigit()) or None
    if not (barcode or (q and q.strip()) or (catno and catno.strip())):
        raise HTTPException(400, "Indique un code-barres, un texte ou un numéro de catalogue.")
    results = await discogs.search(barcode=barcode, q=(q or "").strip() or None, catno=(catno or "").strip() or None)
    if barcode and not results:
        # Un UPC-A (12 chiffres) est lu « 0 + UPC » en EAN-13 : on essaie l'autre écriture
        alt = barcode[1:] if len(barcode) == 13 and barcode.startswith("0") else ("0" + barcode if len(barcode) == 12 else None)
        if alt:
            results = await discogs.search(barcode=alt)
    return services.annotate(results)


@app.get("/api/release/{release_id}", dependencies=[user])
async def release(release_id: int) -> dict[str, Any]:
    info = await discogs.release(release_id)
    info.update(services.match(info))
    info["prices"] = await services.release_prices(release_id)
    return info


# --- bilan, import ----------------------------------------------------------
@app.get("/api/stats", dependencies=[Depends(auth.require_user_or_key)])
def stats() -> dict[str, Any]:
    return services.stats()


@app.get("/api/export.csv", dependencies=[user])
def export_csv() -> RawResponse:
    body = services.export_csv()
    return RawResponse(
        body, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sillon-vinyles.csv"'},
    )


@app.post("/api/import", dependencies=[user])
async def start_import(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    kind = payload.get("kind")
    if kind not in ("collection", "wantlist"):
        raise HTTPException(400, "kind doit valoir collection ou wantlist")
    if services.import_state["running"]:
        raise HTTPException(409, "Un import est déjà en cours.")
    if not discogs.configured:
        raise HTTPException(503, "Le token Discogs n'est pas configuré (DISCOGS_TOKEN).")
    services.import_state.update(running=True, kind=kind, done=0, added=0, skipped=0, error=None)
    spawn(services.run_import(kind))
    return services.import_state


@app.get("/api/import", dependencies=[user])
def import_status() -> dict[str, Any]:
    return services.import_state


@app.post("/api/refresh-all", dependencies=[user])
async def refresh_all() -> dict[str, bool]:
    spawn(services.refresh_all())
    return {"ok": True}
