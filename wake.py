"""Wake-on-LAN / HTTP-Wake Handler."""

import logging
import socket
import struct

import httpx

from .config import WAKE_MODE, WAKE_WOL_MAC, WAKE_HTTP_URL
from .db import log_event

logger = logging.getLogger(__name__)


async def send_wake(db, httpx_client: httpx.AsyncClient) -> dict:
    """Sendet Wake-Signal basierend auf WAKE_MODE."""
    if WAKE_MODE == "wol":
        result = _send_wol(WAKE_WOL_MAC)
        await log_event(db, "wake_sent", f"WoL to {WAKE_WOL_MAC}: {'ok' if result else 'failed'}")
        return {"mode": "wol", "mac": WAKE_WOL_MAC, "success": result}

    elif WAKE_MODE == "http":
        try:
            resp = await httpx_client.post(WAKE_HTTP_URL, timeout=10.0)
            success = resp.status_code < 400
            await log_event(db, "wake_sent", f"HTTP POST {WAKE_HTTP_URL}: {resp.status_code}")
            return {"mode": "http", "url": WAKE_HTTP_URL, "success": success, "status_code": resp.status_code}
        except Exception as e:
            logger.error("HTTP wake failed: %s", e)
            await log_event(db, "wake_error", str(e))
            return {"mode": "http", "url": WAKE_HTTP_URL, "success": False, "error": str(e)}

    elif WAKE_MODE == "none":
        await log_event(db, "wake_skipped", "WAKE_MODE=none")
        return {"mode": "none", "success": False, "message": "Wake disabled (WAKE_MODE=none)"}

    return {"mode": WAKE_MODE, "success": False, "error": f"Unknown WAKE_MODE: {WAKE_MODE}"}


def _send_wol(mac_address: str) -> bool:
    """Sendet Wake-on-LAN Magic Packet an Broadcast-Adresse."""
    if not mac_address:
        logger.warning("No WoL MAC configured")
        return False

    # MAC normalisieren
    mac = mac_address.replace(":", "").replace("-", "").lower()
    if len(mac) != 12:
        logger.error("Invalid MAC address: %s", mac_address)
        return False

    try:
        magic_packet = bytes.fromhex("FF" * 6 + mac * 16)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(magic_packet, ("255.255.255.255", 9))
        sock.close()
        logger.info("WoL packet sent to %s", mac_address)
        return True
    except Exception as e:
        logger.error("WoL failed: %s", e)
        return False
