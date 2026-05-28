"""DeepAgent Gateway — FastAPI Hauptanwendung.

Reverse Proxy zum echten DeepAgentUI (online) + Fallback-API/UI (offline).
"""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import (
    GATEWAY_HOST,
    GATEWAY_PUBLIC_PORT,
    DEEPAGENT_HEALTH_URL,
    HEALTH_CHECK_INTERVAL,
    HEALTH_CHECK_TIMEOUT,
    HEALTH_CHECK_UP_THRESHOLD,
    GATEWAY_ADMIN_TOKEN,
    GATEWAY_LOG_LEVEL,
    GATEWAY_MEDIA_BASE_URL,
    WAKE_AUTO_ENABLED,
    WAKE_UNRAID_URL,
)
from .db import get_db, log_event, vacuum_if_needed, get_setting, set_setting
from .proxy import proxy_request
from .queue import (
    enqueue_message,
    attach_media,
    get_history,
    flush_to_ai_stack,
    cleanup_old_media,
    cleanup_old_messages,
)
from .wake import send_wake

logging.basicConfig(
    level=getattr(logging, GATEWAY_LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# --- Global State ---
_server_online: bool = False
_server_online_count: int = 0  # Health-Check Hysterese
_db: aiosqlite.Connection | None = None
_httpx_client: httpx.AsyncClient | None = None

STATIC_DIR = Path(__file__).parent / "static"


# =============================================================================
# Lifecycle
# =============================================================================


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _db, _httpx_client

    logger.info("Gateway starting...")

    # DB initialisieren
    _db = await get_db()
    await log_event(_db, "gateway_start", f"Port {GATEWAY_PUBLIC_PORT}")

    # httpx Client
    _httpx_client = httpx.AsyncClient(timeout=httpx.Timeout(60.0))

    # Background: Health-Check-Loop
    health_task = asyncio.create_task(_health_check_loop())

    yield

    # Shutdown
    logger.info("Gateway shutting down...")
    health_task.cancel()
    try:
        await health_task
    except asyncio.CancelledError:
        pass

    if _httpx_client:
        await _httpx_client.aclose()
    if _db:
        await log_event(_db, "gateway_stop", "")
        await _db.close()


# =============================================================================
# App
# =============================================================================

app = FastAPI(title="DeepAgent Gateway", lifespan=lifespan)

# Static files (Fallback-UI)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# =============================================================================
# Health Check Loop (Background)
# =============================================================================


async def _health_check_loop():
    global _server_online, _server_online_count

    while True:
        try:
            resp = await _httpx_client.get(
                DEEPAGENT_HEALTH_URL, timeout=HEALTH_CHECK_TIMEOUT
            )
            healthy = resp.status_code < 500
        except Exception:
            healthy = False

        if healthy:
            _server_online_count = min(
                _server_online_count + 1, HEALTH_CHECK_UP_THRESHOLD
            )
            if not _server_online and _server_online_count >= HEALTH_CHECK_UP_THRESHOLD:
                _server_online = True
                logger.info("Target server is ONLINE")
                await log_event(_db, "server_up", "Target became reachable")
                # Flush queued messages
                try:
                    flush_result = await flush_to_ai_stack(_db, _httpx_client)
                    logger.info("Flush result: %s", flush_result)
                except Exception as e:
                    logger.error("Auto-flush on server_up failed: %s", e)
        else:
            _server_online_count = 0
            if _server_online:
                _server_online = False
                logger.info("Target server is OFFLINE")
                await log_event(_db, "server_down", "Target unreachable")
                # Auto-wake: check saved setting + Unraid URL
                try:
                    auto_wake = await get_setting(_db, "auto_wake", "true" if WAKE_AUTO_ENABLED else "false")
                    if auto_wake == "true":
                        logger.info("Auto-wake triggered")
                        await _auto_wake(_db, _httpx_client)
                except Exception as e:
                    logger.error("Auto-wake failed: %s", e)

        await asyncio.sleep(HEALTH_CHECK_INTERVAL)


# =============================================================================
# Middleware: Online/Offline Routing
# =============================================================================


@app.middleware("http")
async def gateway_router(request: Request, call_next):
    """Leitet Requests entweder zum Target (online) oder zur API (offline)."""
    path = request.url.path

    # Gateway-API-Routen immer lokal behandeln
    if path.startswith("/api/gateway/") or path == "/health":
        return await call_next(request)

    # Static files lokal
    if path.startswith("/static/"):
        return await call_next(request)

    # Online → Proxy zum echten DeepAgentUI
    if _server_online:
        try:
            return await proxy_request(request, _httpx_client)
        except Exception as e:
            logger.warning("Proxy request failed, falling back: %s", e)

    # Offline (oder Proxy-Fehler) → Fallback-UI
    if path == "/" or path == "/index.html" or path == "":
        fallback_path = STATIC_DIR / "fallback.html"
        if fallback_path.exists():
            return FileResponse(
                fallback_path, media_type="text/html; charset=utf-8"
            )
        return HTMLResponse(
            "<h1>DeepAgent Gateway</h1><p>Offline — Server nicht erreichbar.</p>",
            status_code=503,
        )

    # Next.js static asset requests im Offline-Modus → 503
    return JSONResponse(
        {"error": "Server offline", "status": "offline"},
        status_code=503,
    )


# =============================================================================
# Gateway API Routes
# =============================================================================


@app.get("/health")
async def health():
    """Gateway-eigener Health-Check."""
    return {
        "status": "ok",
        "server_online": _server_online,
        "gateway": "running",
    }


@app.get("/api/gateway/status")
async def gateway_status():
    """Status des Gateways und des Target-Servers."""
    return {
        "gateway": "running",
        "server": "online" if _server_online else "offline",
        "server_url": DEEPAGENT_HEALTH_URL,
    }


@app.post("/api/gateway/message")
async def gateway_message(
    session_id: str = Form(default="default"),
    content: str = Form(default=""),
    file: UploadFile | None = File(default=None),
):
    """Nimmt eine Chat-Message an (mit optionalem Media-Upload)."""
    if not content and not file:
        raise HTTPException(400, "content or file required")

    message_id = None

    if content:
        message_id = await enqueue_message(_db, session_id, "user", content)

    if file:
        if not message_id:
            message_id = await enqueue_message(
                _db, session_id, "user", f"[File: {file.filename}]"
            )
        file_content = await file.read()
        media_info = await attach_media(
            _db, message_id, file.filename or "upload", file_content,
            file.content_type or "application/octet-stream",
        )

    await cleanup_old_media(_db)
    await cleanup_old_messages(_db)
    await vacuum_if_needed(_db)

    return {
        "status": "queued",
        "message_id": message_id,
        "server_online": _server_online,
    }


@app.get("/api/gateway/history")
async def gateway_history(session_id: str = "default", limit: int = 100):
    """Gibt den Message-Verlauf zurück."""
    messages = await get_history(_db, session_id, limit)
    return {"session_id": session_id, "messages": messages}


@app.post("/api/gateway/wake")
async def gateway_wake():
    """Löst Wake-on-LAN oder HTTP-Wake aus."""
    result = await send_wake(_db, _httpx_client)
    return result


@app.post("/api/gateway/flush-queue")
async def gateway_flush(authorization: str | None = None):
    """Flusht queued Messages an den AI-Stack (Admin-only)."""
    if GATEWAY_ADMIN_TOKEN:
        if not authorization:
            raise HTTPException(401, "Authorization required")
        expected = f"Bearer {GATEWAY_ADMIN_TOKEN}"
        if authorization != expected:
            raise HTTPException(403, "Invalid token")

    if not _server_online:
        raise HTTPException(
            503, "Cannot flush: target server is offline"
        )

    result = await flush_to_ai_stack(_db, _httpx_client)
    return result


@app.get("/api/gateway/media/{media_id}")
async def gateway_media(media_id: str):
    """Dient eine gespeicherte Mediendatei aus."""
    cursor = await _db.execute(
        "SELECT file_path, mime_type, filename FROM media WHERE id = ?",
        (media_id,),
    )
    row = await cursor.fetchone()
    if not row:
        raise HTTPException(404, "Media not found")

    file_path = Path(row["file_path"])
    if not file_path.exists():
        raise HTTPException(404, "Media file missing")

    return FileResponse(
        file_path,
        media_type=row["mime_type"],
        filename=row["filename"],
    )


@app.get("/api/gateway/media")
async def gateway_media_list():
    """Listet alle gespeicherten Mediendateien."""
    cursor = await _db.execute(
        "SELECT id, filename, mime_type, size_bytes, created_at FROM media ORDER BY created_at DESC LIMIT 100"
    )
    rows = await cursor.fetchall()
    media_list = []
    for row in rows:
        d = dict(row)
        if GATEWAY_MEDIA_BASE_URL:
            d["url"] = f"{GATEWAY_MEDIA_BASE_URL}/api/gateway/media/{d['id']}"
        else:
            d["url"] = f"/api/gateway/media/{d['id']}"
        media_list.append(d)
    return {"media": media_list, "count": len(media_list)}


@app.get("/api/gateway/settings")
async def gateway_get_settings():
    """Gibt die aktuellen Einstellungen zurück."""
    auto_wake = await get_setting(
        _db, "auto_wake", "true" if WAKE_AUTO_ENABLED else "false"
    )
    return {
        "auto_wake": auto_wake == "true",
        "auto_wake_enabled_default": WAKE_AUTO_ENABLED,
        "wake_unraid_url": WAKE_UNRAID_URL,
    }


@app.post("/api/gateway/settings")
async def gateway_set_settings(request: Request):
    """Speichert Einstellungen (auto_wake toggle)."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Invalid JSON")

    if "auto_wake" in body:
        val = "true" if body["auto_wake"] else "false"
        await set_setting(_db, "auto_wake", val)
        await log_event(_db, "setting_changed", f"auto_wake={val}")
        return {"ok": True, "auto_wake": body["auto_wake"]}

    return {"ok": False, "error": "no supported settings"}


async def _auto_wake(db, httpx_client):
    """Sendet auto-wake: Unraid URL + WoL/HTTP je nach WAKE_MODE."""
    from .wake import send_wake

    # 1. Unraid URL (VM-Host)
    if WAKE_UNRAID_URL:
        try:
            resp = await httpx_client.post(WAKE_UNRAID_URL, timeout=10.0)
            logger.info("Unraid wake: %s -> %s", WAKE_UNRAID_URL, resp.status_code)
            await log_event(db, "auto_wake_unraid", f"status={resp.status_code}")
        except Exception as e:
            logger.warning("Unraid wake failed: %s", e)

    # 2. Standard wake (WoL oder HTTP)
    await send_wake(db, httpx_client)


# =============================================================================
# Entrypoint
# =============================================================================

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "deepagent_gateway.main:app",
        host=GATEWAY_HOST,
        port=GATEWAY_PUBLIC_PORT,
        log_level=GATEWAY_LOG_LEVEL,
    )
