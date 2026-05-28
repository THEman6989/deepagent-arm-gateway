#!/bin/bash
# DeepAgent ARM Gateway — Auto-Update Script
# Wird vom systemd-Timer alle 30 Min aufgerufen.
# Pulled den neuesten Stand von GitHub und restartet den Service wenn nötig.
set -e

REPO_DIR="/opt/deepagent-arm-gateway"
SERVICE="deepagent-gateway"

cd "$REPO_DIR"

# Fetch ohne Merge — kein Netz = kein Fehler
git fetch origin master 2>/dev/null || exit 0

BEFORE=$(git rev-parse HEAD)
AFTER=$(git rev-parse origin/master 2>/dev/null || echo "$BEFORE")

if [ "$BEFORE" != "$AFTER" ]; then
    echo "[$(date -Iseconds)] Update: $BEFORE -> $AFTER"

    # Pull
    git pull origin master

    # Dependencies updaten (nur requirements.txt)
    if [ -f requirements.txt ]; then
        ./venv/bin/pip install -q -r requirements.txt || true
    fi

    # Service neustarten
    systemctl restart "$SERVICE"
    echo "[$(date -Iseconds)] Restarted $SERVICE"
else
    echo "[$(date -Iseconds)] No updates ($BEFORE)"
fi
