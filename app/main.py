from __future__ import annotations

import logging
import socket
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import (
    CERT_PATH,
    DB_PATH,
    KEY_PATH,
    SERVICE_CATALOG,
    STATIC_DIR,
    ensure_data_dirs,
    load_settings,
)
from app.db import Database
from app.discovery import DiscoveryService
from app.tv import TVManager, normalize_deep_link

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _get_bonjour_and_lan_urls(port: int) -> tuple[str, str]:
    raw_host = socket.gethostname().split(".")[0]
    bonjour_url = f"http://{raw_host}.local:{port}"
    lan_ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            lan_ip = s.getsockname()[0]
    except OSError:
        pass
    lan_url = f"http://{lan_ip}:{port}"
    return bonjour_url, lan_url


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_data_dirs()
    settings = load_settings()
    db = Database(DB_PATH)
    discovery = DiscoveryService(settings=settings, db=db)
    last_launch = db.get_last_launch()

    tv_manager = TVManager(
        cert_path=CERT_PATH,
        key_path=KEY_PATH,
        configured_ip=settings.google_tv_ip,
        cec_wake_delay_seconds=settings.cec_wake_delay_seconds,
        last_launched=last_launch,
    )

    app.state.settings = settings
    app.state.db = db
    app.state.discovery = discovery
    app.state.tv = tv_manager

    tv_manager.start()

    bonjour_url, lan_url = _get_bonjour_and_lan_urls(settings.port)
    print("\n" + "=" * 60)
    print("  Living Room TV Control is running!")
    print(f"  Bonjour URL (iPad/iPhone): {bonjour_url}")
    print(f"  LAN IP URL:                {lan_url}")
    print("=" * 60 + "\n", flush=True)

    try:
        yield
    finally:
        await tv_manager.stop()
        db.close()


app = FastAPI(title="Living Room TV Control", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class LaunchRequest(BaseModel):
    tmdb_id: int
    media_type: str
    title: str
    year: Optional[str] = ""
    poster_path: Optional[str] = ""
    service: str
    deep_link: Optional[str] = None


class RemoteKeyRequest(BaseModel):
    key: str


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def get_status() -> dict:
    return app.state.tv.get_status()


@app.get("/api/recent")
async def get_recent() -> dict:
    items = app.state.db.get_recent_launches(limit=16)
    return {"results": items}


@app.get("/api/search")
async def search(q: str = Query("", min_length=0)) -> dict:
    try:
        return await app.state.discovery.search_titles(q)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Search failed")
        raise HTTPException(status_code=502, detail=f"TMDB search failed: {exc}") from exc


@app.get("/api/discover")
async def discover(
    media_type: str = Query("movie"),
    category: str = Query("all"),
    page: int = Query(1, ge=1),
) -> dict:
    try:
        return await app.state.discovery.discover_titles(
            media_type=media_type, category=category, page=page
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Discover failed")
        raise HTTPException(status_code=502, detail=f"TMDB discover failed: {exc}") from exc


@app.post("/api/launch")
async def launch_title(req: LaunchRequest) -> dict:
    service = req.service.strip().lower()
    if service not in SERVICE_CATALOG:
        raise HTTPException(status_code=400, detail=f"Unsupported service: {req.service}")

    is_fallback = False
    if req.deep_link:
        deep_link = normalize_deep_link(service, req.deep_link)
    else:
        resolved = await app.state.discovery.resolve_deep_link(
            tmdb_id=req.tmdb_id,
            media_type=req.media_type,
            title=req.title,
            year=req.year or "",
            service=service,
        )
        deep_link = normalize_deep_link(service, resolved["url"])
        is_fallback = bool(resolved["is_fallback"])

    launch_meta = {
        "tmdb_id": req.tmdb_id,
        "media_type": req.media_type,
        "title": req.title,
        "year": req.year or "",
        "poster_path": req.poster_path or "",
        "poster_url": (
            f"/api/poster/{req.poster_path.lstrip('/')}" if req.poster_path else ""
        ),
        "service": service,
        "service_name": SERVICE_CATALOG[service].name,
        "is_fallback": is_fallback,
    }

    try:
        result = await app.state.tv.wake_and_launch(deep_link, launch_meta)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    app.state.db.record_launch(
        tmdb_id=req.tmdb_id,
        media_type=req.media_type,
        title=req.title,
        year=req.year or "",
        poster_path=req.poster_path or "",
        service=service,
        deep_link=deep_link,
        is_fallback=is_fallback,
    )

    return {
        "ok": True,
        "woke_tv": result["woke_tv"],
        "deep_link": deep_link,
        "is_fallback": is_fallback,
        "service_name": SERVICE_CATALOG[service].name,
        "title": req.title,
    }


@app.post("/api/launch/resend")
async def resend_last_launch() -> dict:
    try:
        result = await app.state.tv.resend_last()
        return {
            "ok": True,
            "woke_tv": result["woke_tv"],
            "deep_link": result["deep_link"],
            "last_launched": result["last_launched"],
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/remote/key")
async def send_remote_key(req: RemoteKeyRequest) -> dict:
    try:
        await app.state.tv.send_key(req.key)
        return {"ok": True, "key": req.key.strip().upper()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/poster/{filename}")
async def get_poster(filename: str) -> FileResponse:
    poster_path = await app.state.discovery.get_or_download_poster(filename)
    if not poster_path:
        raise HTTPException(status_code=404, detail="Poster not found")
    return FileResponse(
        poster_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=604800"},
    )
