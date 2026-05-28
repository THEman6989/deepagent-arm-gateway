"""DeepAgent Gateway Configuration — alles via ENV, keine Magic Values."""

import os
from pathlib import Path


# --- Gateway Identity ---
GATEWAY_PUBLIC_PORT = int(os.environ.get("GATEWAY_PUBLIC_PORT", "3000"))
GATEWAY_HOST = os.environ.get("GATEWAY_HOST", "0.0.0.0")

# --- DeepAgent Target (der echte Server) ---
DEEPAGENT_TARGET_URL = os.environ.get(
    "DEEPAGENT_TARGET_URL", "http://deepagent-server:3000"
)
DEEPAGENT_HEALTH_URL = os.environ.get(
    "DEEPAGENT_HEALTH_URL", f"{DEEPAGENT_TARGET_URL.rstrip('/')}/"
)

# --- Health Check ---
HEALTH_CHECK_INTERVAL = int(os.environ.get("HEALTH_CHECK_INTERVAL", "10"))
HEALTH_CHECK_TIMEOUT = int(os.environ.get("HEALTH_CHECK_TIMEOUT", "5"))
HEALTH_CHECK_UP_THRESHOLD = int(
    os.environ.get("HEALTH_CHECK_UP_THRESHOLD", "2")
)

# --- Queue Ingest (AI-Stack Endpoint) ---
AI_STACK_QUEUE_INGEST_URL = os.environ.get(
    "AI_STACK_QUEUE_INGEST_URL",
    "http://deepagent-server:8123/api/queue/ingest",
)
AI_STACK_QUEUE_INGEST_TOKEN = os.environ.get(
    "AI_STACK_QUEUE_INGEST_TOKEN", ""
)

# --- Wake ---
WAKE_MODE = os.environ.get("WAKE_MODE", "none")  # wol | http | none
WAKE_WOL_MAC = os.environ.get("WAKE_WOL_MAC", "")
WAKE_HTTP_URL = os.environ.get("WAKE_HTTP_URL", "")
WAKE_UNRAID_URL = os.environ.get("WAKE_UNRAID_URL", "")
WAKE_AUTO_ENABLED = os.environ.get(
    "WAKE_AUTO_ENABLED", "true"
).lower() in {"1", "true", "yes", "on"}

# --- Storage ---
GATEWAY_DB_PATH = os.environ.get(
    "GATEWAY_DB_PATH", "/var/lib/deepagent-gateway/gateway.db"
)
GATEWAY_MEDIA_DIR = os.environ.get(
    "GATEWAY_MEDIA_DIR", "/var/lib/deepagent-gateway/media"
)
GATEWAY_MEDIA_LIMIT_MB = int(os.environ.get("GATEWAY_MEDIA_LIMIT_MB", "2048"))
GATEWAY_TEXT_LIMIT_MB = int(os.environ.get("GATEWAY_TEXT_LIMIT_MB", "3072"))

# --- Security ---
GATEWAY_ADMIN_TOKEN = os.environ.get("GATEWAY_ADMIN_TOKEN", "")
GATEWAY_MEDIA_BASE_URL = os.environ.get("GATEWAY_MEDIA_BASE_URL", "")

# --- Logging ---
GATEWAY_LOG_LEVEL = os.environ.get("GATEWAY_LOG_LEVEL", "info")

# Derived
DB_DIR = Path(GATEWAY_DB_PATH).parent
MEDIA_DIR_PATH = Path(GATEWAY_MEDIA_DIR)
