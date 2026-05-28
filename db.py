"""SQLite database layer — Schema, Migrations, Verbindungs-Pool."""

import aiosqlite
import logging
from pathlib import Path

from .config import DB_DIR, GATEWAY_DB_PATH

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT DEFAULT (datetime('now')),
    title TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id),
    role TEXT CHECK(role IN ('user', 'assistant', 'system')),
    content TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    status TEXT DEFAULT 'queued'
);

CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    message_id TEXT REFERENCES messages(id),
    filename TEXT,
    mime_type TEXT,
    file_path TEXT,
    size_bytes INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS gateway_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT,
    detail TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS gateway_settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_status ON messages(status);
CREATE INDEX IF NOT EXISTS idx_media_message ON media(message_id);
CREATE INDEX IF NOT EXISTS idx_events_type ON gateway_events(event_type);
"""

PRAGMAS = [
    "PRAGMA journal_mode=WAL",       # SD-Karten-schonend
    "PRAGMA synchronous=NORMAL",     # Sicher genug, weniger Syncs
    "PRAGMA cache_size=-8000",       # 8 MB Cache
    "PRAGMA temp_store=MEMORY",      # Temp in RAM, nicht auf SD
    "PRAGMA mmap_size=268435456",    # 256 MB mmap
]


async def get_db() -> aiosqlite.Connection:
    """Erstellt/öffnet die DB und führt Migrationen aus."""
    DB_DIR.mkdir(parents=True, exist_ok=True)

    db = await aiosqlite.connect(str(GATEWAY_DB_PATH))
    db.row_factory = aiosqlite.Row

    for pragma in PRAGMAS:
        await db.execute(pragma)

    await db.executescript(SCHEMA)
    await db.commit()

    return db


async def log_event(db: aiosqlite.Connection, event_type: str, detail: str = ""):
    """Schreibt ein Log-Event in die gateway_events Tabelle."""
    await db.execute(
        "INSERT INTO gateway_events (event_type, detail) VALUES (?, ?)",
        (event_type, detail),
    )
    await db.commit()


async def get_db_size_mb(db: aiosqlite.Connection) -> float:
    """Gibt die DB-Größe in MB zurück."""
    path = Path(GATEWAY_DB_PATH)
    if path.exists():
        return path.stat().st_size / (1024 * 1024)
    return 0.0


async def vacuum_if_needed(db: aiosqlite.Connection):
    """VACUUM wenn die DB > 50% Fragmentierung hat."""
    # Einfache Heuristik: VACUUM alle 1000 Events
    cursor = await db.execute("SELECT COUNT(*) FROM gateway_events")
    count = (await cursor.fetchone())[0]
    if count > 0 and count % 1000 == 0:
        logger.info("Running VACUUM (event count: %d)", count)
        await db.execute("VACUUM")


async def get_setting(db: aiosqlite.Connection, key: str, default: str = "") -> str:
    """Liest eine Einstellung aus gateway_settings."""
    cursor = await db.execute(
        "SELECT value FROM gateway_settings WHERE key = ?", (key,)
    )
    row = await cursor.fetchone()
    return row["value"] if row else default


async def set_setting(db: aiosqlite.Connection, key: str, value: str) -> None:
    """Speichert eine Einstellung in gateway_settings."""
    await db.execute(
        "INSERT OR REPLACE INTO gateway_settings (key, value) VALUES (?, ?)",
        (key, value),
    )
    await db.commit()
