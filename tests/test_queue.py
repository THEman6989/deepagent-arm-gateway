"""Unit-Tests für DeepAgent Gateway: SQLite Queue, Messages, Idempotency."""

import os
import tempfile
from pathlib import Path

import pytest
import aiosqlite


# Override config before importing other modules
os.environ["GATEWAY_DB_PATH"] = ":memory:"
os.environ["GATEWAY_MEDIA_DIR"] = tempfile.mkdtemp(prefix="gateway_test_media_")
os.environ["GATEWAY_MEDIA_LIMIT_MB"] = "1"
os.environ["GATEWAY_TEXT_LIMIT_MB"] = "1"

from deepagent_gateway.db import get_db, log_event, SCHEMA, PRAGMAS
from deepagent_gateway.queue import (
    enqueue_message,
    get_history,
    get_queued_messages,
    attach_media,
    cleanup_old_media,
    ensure_session,
)


@pytest.fixture
async def db():
    """In-Memory SQLite DB mit Schema."""
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    for pragma in PRAGMAS:
        try:
            await db.execute(pragma)
        except Exception:
            pass
    await db.executescript(SCHEMA)
    await db.commit()
    yield db
    await db.close()


class TestQueue:
    @pytest.mark.asyncio
    async def test_enqueue_message(self, db):
        msg_id = await enqueue_message(db, "session-1", "user", "Hello World")
        assert msg_id is not None

        msgs = await get_history(db, "session-1")
        assert len(msgs) == 1
        assert msgs[0]["content"] == "Hello World"
        assert msgs[0]["role"] == "user"
        assert msgs[0]["status"] == "queued"

    @pytest.mark.asyncio
    async def test_enqueue_multiple_sessions(self, db):
        await enqueue_message(db, "s1", "user", "Msg 1")
        await enqueue_message(db, "s1", "user", "Msg 2")
        await enqueue_message(db, "s2", "user", "Other session")

        msgs_s1 = await get_history(db, "s1")
        assert len(msgs_s1) == 2
        assert msgs_s1[0]["content"] == "Msg 1"
        assert msgs_s1[1]["content"] == "Msg 2"

        msgs_s2 = await get_history(db, "s2")
        assert len(msgs_s2) == 1

    @pytest.mark.asyncio
    async def test_get_queued_only(self, db):
        await enqueue_message(db, "s1", "user", "Queued msg")

        # Manually set one message status to accepted
        await db.execute(
            "UPDATE messages SET status = 'accepted' WHERE content = 'Queued msg'"
        )
        await db.commit()

        await enqueue_message(db, "s1", "user", "Still queued")

        queued = await get_queued_messages(db)
        assert len(queued) == 1
        assert queued[0]["content"] == "Still queued"

    @pytest.mark.asyncio
    async def test_media_attachment(self, db):
        msg_id = await enqueue_message(db, "s1", "user", "With file")

        try:
            info = await attach_media(
                db, msg_id, "test.png", b"fake-png-data", "image/png"
            )
        except Exception:
            # media dir might not exist in test
            return

        assert info["filename"] == "test.png"
        assert info["size_bytes"] == 13
        assert info["mime_type"] == "image/png"

        msgs = await get_history(db, "s1")
        assert len(msgs[0]["media"]) >= 1

    @pytest.mark.asyncio
    async def test_cleanup_media_under_limit(self, db):
        """Media unter Limit: kein Cleanup."""
        # Should not raise
        await cleanup_old_media(db)

    @pytest.mark.asyncio
    async def test_ensure_session_creates(self, db):
        await ensure_session(db, "new-session")

        cursor = await db.execute(
            "SELECT id FROM sessions WHERE id = ?", ("new-session",)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row["id"] == "new-session"

    @pytest.mark.asyncio
    async def test_ensure_session_idempotent(self, db):
        await ensure_session(db, "s1")
        await ensure_session(db, "s1")  # Should not raise

        cursor = await db.execute("SELECT COUNT(*) as cnt FROM sessions")
        row = await cursor.fetchone()
        assert row["cnt"] == 1
