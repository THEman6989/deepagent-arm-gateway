"""Message Queue — enqueue, dequeue, flush, idempotency, cleanup."""

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite

from .config import (
    GATEWAY_MEDIA_LIMIT_MB,
    GATEWAY_MEDIA_DIR,
    MEDIA_DIR_PATH,
    AI_STACK_QUEUE_INGEST_URL,
    AI_STACK_QUEUE_INGEST_TOKEN,
    GATEWAY_MEDIA_BASE_URL,
)
from .db import log_event

logger = logging.getLogger(__name__)


async def ensure_session(db: aiosqlite.Connection, session_id: str) -> None:
    """Stellt sicher, dass eine Session existiert."""
    await db.execute(
        "INSERT OR IGNORE INTO sessions (id) VALUES (?)", (session_id,)
    )
    await db.commit()


async def enqueue_message(
    db: aiosqlite.Connection,
    session_id: str,
    role: str,
    content: str,
    message_id: Optional[str] = None,
) -> str:
    """Fügt eine Message zur Queue hinzu. Returns message_id."""
    if message_id is None:
        message_id = str(uuid.uuid4())

    await ensure_session(db, session_id)

    await db.execute(
        """INSERT OR IGNORE INTO messages (id, session_id, role, content, status)
           VALUES (?, ?, ?, ?, 'queued')""",
        (message_id, session_id, role, content),
    )
    await db.commit()
    await log_event(db, "message_queued", json.dumps({"message_id": message_id}))
    return message_id


async def attach_media(
    db: aiosqlite.Connection,
    message_id: str,
    filename: str,
    content: bytes,
    mime_type: str = "application/octet-stream",
) -> dict:
    """Speichert eine Mediendatei und verknüpft sie mit einer Message."""
    media_id = str(uuid.uuid4())
    MEDIA_DIR_PATH.mkdir(parents=True, exist_ok=True)

    # Datei speichern
    ext = Path(filename).suffix or ".bin"
    safe_name = f"{media_id}{ext}"
    file_path = MEDIA_DIR_PATH / safe_name
    file_path.write_bytes(content)
    size_bytes = len(content)

    await db.execute(
        """INSERT INTO media (id, message_id, filename, mime_type, file_path, size_bytes)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (media_id, message_id, filename, mime_type, str(file_path), size_bytes),
    )
    await db.commit()

    return {
        "media_id": media_id,
        "filename": filename,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
    }


async def get_history(
    db: aiosqlite.Connection,
    session_id: Optional[str] = None,
    limit: int = 100,
) -> list[dict]:
    """Gibt den Message-Verlauf zurück."""
    if session_id:
        query = """SELECT m.*, GROUP_CONCAT(json_object(
            'media_id', d.id, 'filename', d.filename, 'mime_type', d.mime_type
        )) as media_json
        FROM messages m
        LEFT JOIN media d ON m.id = d.message_id
        WHERE m.session_id = ?
        GROUP BY m.id
        ORDER BY m.created_at ASC
        LIMIT ?"""
        params = (session_id, limit)
    else:
        query = """SELECT m.*, GROUP_CONCAT(json_object(
            'media_id', d.id, 'filename', d.filename, 'mime_type', d.mime_type
        )) as media_json
        FROM messages m
        LEFT JOIN media d ON m.id = d.message_id
        GROUP BY m.id
        ORDER BY m.created_at DESC
        LIMIT ?"""
        params = (limit,)

    cursor = await db.execute(query, params)
    rows = await cursor.fetchall()
    return [_row_to_dict(row) for row in rows]


def _row_to_dict(row: aiosqlite.Row) -> dict:
    """Konvertiert aiosqlite.Row zu dict, parsed media_json."""
    d = dict(row)
    media_raw = d.pop("media_json", None)
    if media_raw and media_raw != "null":
        try:
            d["media"] = json.loads(f"[{media_raw}]") if media_raw else []
        except json.JSONDecodeError:
            d["media"] = []
    else:
        d["media"] = []
    return d


async def get_queued_messages(db: aiosqlite.Connection) -> list[dict]:
    """Gibt alle Messages mit Status 'queued' zurück (mit Media-Download-URLs)."""
    cursor = await db.execute(
        """SELECT m.*, GROUP_CONCAT(json_object(
            'media_id', d.id, 'filename', d.filename, 'mime_type', d.mime_type,
            'media_url', CASE WHEN ? != '' THEN ? || '/api/gateway/media/' || d.id ELSE NULL END
        )) as media_json
        FROM messages m
        LEFT JOIN media d ON m.id = d.message_id
        WHERE m.status = 'queued'
        GROUP BY m.id
        ORDER BY m.created_at ASC""",
        (GATEWAY_MEDIA_BASE_URL, GATEWAY_MEDIA_BASE_URL),
    )
    rows = await cursor.fetchall()
    return [_row_to_dict(row) for row in rows]


async def flush_to_ai_stack(
    db: aiosqlite.Connection,
    httpx_client,
) -> dict:
    """Sendet queued Messages an den AI-Stack und updated den Status."""
    queued = await get_queued_messages(db)
    if not queued:
        return {"flushed": 0, "accepted": [], "duplicates": [], "failed": []}

    payload = {"messages": queued}

    headers = {"Content-Type": "application/json"}
    if AI_STACK_QUEUE_INGEST_TOKEN:
        headers["Authorization"] = f"Bearer {AI_STACK_QUEUE_INGEST_TOKEN}"

    try:
        response = await httpx_client.post(
            AI_STACK_QUEUE_INGEST_URL,
            json=payload,
            headers=headers,
            timeout=30.0,
        )
        response.raise_for_status()
        result = response.json()
    except Exception as e:
        logger.error("Flush to AI stack failed: %s", e)
        await log_event(db, "flush_error", str(e))
        return {"flushed": 0, "accepted": [], "duplicates": [], "failed": [m["id"] for m in queued], "error": str(e)}

    await log_event(db, "flush_complete", json.dumps(result))

    # Update Status basierend auf AI-Stack Antwort
    accepted = set(result.get("accepted", []))
    duplicates = set(result.get("duplicates", []))
    failed = set(result.get("failed", []))

    for msg_id in accepted:
        await db.execute(
            "UPDATE messages SET status = 'accepted' WHERE id = ?", (msg_id,)
        )
    for msg_id in duplicates:
        await db.execute(
            "UPDATE messages SET status = 'forwarded' WHERE id = ?", (msg_id,)
        )
    for msg_id in failed:
        await db.execute(
            "UPDATE messages SET status = 'failed' WHERE id = ?", (msg_id,)
        )
    await db.commit()

    return {
        "flushed": len(queued),
        "accepted": list(accepted),
        "duplicates": list(duplicates),
        "failed": list(failed),
    }


async def cleanup_old_media(db: aiosqlite.Connection):
    """Löscht alte Mediendateien wenn Limit überschritten."""
    total_size = 0
    if MEDIA_DIR_PATH.exists():
        for f in MEDIA_DIR_PATH.iterdir():
            if f.is_file():
                total_size += f.stat().st_size

    limit_bytes = GATEWAY_MEDIA_LIMIT_MB * 1024 * 1024

    if total_size > limit_bytes:
        cursor = await db.execute(
            "SELECT id, file_path FROM media ORDER BY created_at ASC"
        )
        rows = await cursor.fetchall()
        for row in rows:
            if total_size <= limit_bytes * 0.8:  # Auf 80% reduzieren
                break
            file_path = Path(row["file_path"])
            if file_path.exists():
                total_size -= file_path.stat().st_size
                file_path.unlink()
            await db.execute("DELETE FROM media WHERE id = ?", (row["id"],))
        await db.commit()
        await log_event(db, "media_cleanup", f"Reduced to ~{total_size / 1024 / 1024:.1f} MB")


async def cleanup_old_messages(
    db: aiosqlite.Connection, max_text_mb: int = None
):
    """Löscht alte Messages wenn DB-Text-Limit überschritten."""
    from .db import get_db_size_mb

    if max_text_mb is None:
        from .config import GATEWAY_TEXT_LIMIT_MB

        max_text_mb = GATEWAY_TEXT_LIMIT_MB

    db_size = await get_db_size_mb(db)
    if db_size > max_text_mb:
        # Lösche Messages älter als 30 Tage
        cursor = await db.execute(
            "DELETE FROM messages WHERE status != 'queued' AND created_at < datetime('now', '-30 days')"
        )
        deleted = cursor.rowcount
        await db.commit()
        if deleted:
            await log_event(db, "message_cleanup", f"Deleted {deleted} old messages")
