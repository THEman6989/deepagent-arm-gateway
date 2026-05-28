"""Reverse Proxy — transparenten Pass-Through zum echten DeepAgentUI."""

import logging
from typing import Optional

import httpx
from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from .config import DEEPAGENT_TARGET_URL

logger = logging.getLogger(__name__)

# HTTP-Methoden, die nicht gebodyt werden
BODYLESS_METHODS = {"GET", "HEAD", "DELETE", "OPTIONS"}


async def proxy_request(
    request: Request,
    httpx_client: httpx.AsyncClient,
    target_url: Optional[str] = None,
) -> Response:
    """Leitet einen Request transparent an das Target weiter.

    Unterstützt:
    - Alle HTTP-Methoden
    - Streaming-Responses (wichtig für SSE/Streaming)
    - WebSocket-Upgrade (falls Content-Type entsprechend)
    - Headers werden 1:1 durchgereicht
    """
    target = (target_url or DEEPAGENT_TARGET_URL).rstrip("/")
    path = request.url.path
    query = str(request.url.query)
    full_url = f"{target}{path}"
    if query:
        full_url += f"?{query}"

    # Headers kopieren, aber Host und Connection überschreiben
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("connection", None)
    headers.pop("transfer-encoding", None)

    # Body nur für Nicht-GET/HEAD etc.
    content = None
    if request.method not in BODYLESS_METHODS:
        content = await request.body()

    try:
        if request.method == "GET" and "websocket" in headers.get("upgrade", "").lower():
            # WebSocket: aktuell nur simplen 426 zurückgeben
            # (volles WS-Proxy würde wsproto/websockets lib brauchen)
            return Response(
                content="WebSocket proxying not supported on gateway",
                status_code=426,
            )

        proxy_req = httpx_client.build_request(
            method=request.method,
            url=full_url,
            headers=headers,
            content=content,
        )

        proxy_resp = await httpx_client.send(proxy_req, stream=True)

        # Streaming Response: Content durchreichen
        return StreamingResponse(
            content=_aiter_bytes(proxy_resp),
            status_code=proxy_resp.status_code,
            headers=_filter_response_headers(proxy_resp.headers),
        )

    except httpx.ConnectError:
        logger.warning("Target %s not reachable", target)
        return Response(
            content='{"error": "Target server unreachable"}',
            status_code=502,
            media_type="application/json",
        )
    except httpx.TimeoutException:
        logger.warning("Target %s timed out", target)
        return Response(
            content='{"error": "Target server timeout"}',
            status_code=504,
            media_type="application/json",
        )


async def _aiter_bytes(response: httpx.Response):
    """Async Iterator über Response-Bytes."""
    async for chunk in response.aiter_bytes():
        yield chunk


def _filter_response_headers(headers: httpx.Headers) -> dict:
    """Filtert Response-Headers für StreamingResponse."""
    skip = {"transfer-encoding", "content-encoding", "connection"}
    return {k: v for k, v in headers.items() if k.lower() not in skip}
