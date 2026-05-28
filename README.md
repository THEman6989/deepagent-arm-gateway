# DeepAgent ARM Gateway

Leichtgewichtiges Always-On-Gateway für ARM64 Single-Board-Computer
(Radxa ROCK 2A, Raspberry Pi 5, Orange Pi).

Bietet dieselbe Browser-URL, egal ob der echte DeepAgent/AI-Server online oder
offline ist:

- **Online**: Transparenter Reverse-Proxy zur echten DeepAgentUI
- **Offline**: Queue-Mode — Messages + Media werden in SQLite gespeichert,
  automatischer Flush bei Server-Start
- **Media Gallery**: Alle hochgeladenen/generierten Medien durchstöberbar
- **Selbe URL**: `http://<board-ip>:3000` — immer

## Hardware

Getestet auf Radxa ROCK 2A (ARM64/aarch64, 4 GB RAM, Armbian).
Kein Node.js, kein Docker (optional), kein AI-Compute auf dem Board.

---

## Installation auf ROCK 2A (Armbian)

```bash
# 1. Repo clonen
sudo mkdir -p /opt/deepagent-arm-gateway
sudo chown $(whoami) /opt/deepagent-arm-gateway
git clone https://github.com/DEIN_USER/deepagent-arm-gateway.git /opt/deepagent-arm-gateway

# 2. Python venv + Dependencies
cd /opt/deepagent-arm-gateway
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 3. Konfiguration
cp .env.example .env
nano .env
# WICHTIG: Mindestens diese anpassen:
#   DEEPAGENT_TARGET_URL=http://192.168.1.100:3000    ← AI-Stack-PC IP
#   DEEPAGENT_HEALTH_URL=http://192.168.1.100:3000/
#   AI_STACK_QUEUE_INGEST_URL=http://192.168.1.100:8123/api/queue/ingest
#   GATEWAY_MEDIA_BASE_URL=http://192.168.1.50:3000    ← ROCK 2A eigene IP
#   WAKE_MODE=wol (oder http/none)
#   WAKE_WOL_MAC=aa:bb:cc:dd:ee:ff

# 4. Datenverzeichnis
sudo mkdir -p /var/lib/deepagent-gateway/media
sudo useradd --system --no-create-home --shell /usr/sbin/nologin deepagent
sudo chown -R deepagent:deepagent /var/lib/deepagent-gateway

# 5. Test-Start
./venv/bin/python -m deepagent_gateway.main
# → http://<ROCK2A-IP>:3000 aufrufen, /health testen

# 6. Systemd installieren
sudo cp systemd/deepagent-gateway.service /etc/systemd/system/
sudo cp systemd/deepagent-gateway-update.service /etc/systemd/system/
sudo cp systemd/deepagent-gateway-update.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now deepagent-gateway
sudo systemctl enable --now deepagent-gateway-update.timer

# 7. Prüfen
sudo systemctl status deepagent-gateway
curl http://localhost:3000/health
```

Danach updated sich das Board selbst: Timer pulled alle 30 Min von GitHub,
bei Änderungen wird der Service automatisch neugestartet.

---

## Netzwerk (feste IPs)

**ROCK 2A:** Feste IP vergeben (z.B. `192.168.1.50`).
In Armbian: `sudo nmtui` → "Edit a connection" → IPv4 → Manual.

**AI-Stack-PC:** Feste IP vergeben (z.B. `192.168.1.100`).

**Gateway .env dann:**
```ini
DEEPAGENT_TARGET_URL=http://192.168.1.100:3000
AI_STACK_QUEUE_INGEST_URL=http://192.168.1.100:8123/api/queue/ingest
GATEWAY_MEDIA_BASE_URL=http://192.168.1.50:3000
```

**Am Handy:** `http://192.168.1.50:3000` — immer dieselbe Adresse.

---

## API-Endpoints

| Endpoint | Beschreibung |
|---|---|
| `GET /health` | Gateway Health (immer) |
| `GET /api/gateway/status` | Server-Status |
| `POST /api/gateway/message` | Message senden (+ optional File) |
| `GET /api/gateway/history?session_id=X` | Chat-Verlauf |
| `GET /api/gateway/media` | Media Gallery (Liste aller Dateien) |
| `GET /api/gateway/media/{id}` | Einzelne Mediendatei |
| `POST /api/gateway/wake` | WoL/HTTP-Wake |
| `POST /api/gateway/flush-queue` | Queue flushen (Admin) |

---

## Media-Management

- **Limit**: 2 GB (`GATEWAY_MEDIA_LIMIT_MB`). Bei Überschreitung werden
  die ältesten Dateien gelöscht, bis wieder unter 80% des Limits.
- **Flush**: Beim Server-Up werden queued Messages an den AI-Stack gesendet.
  Media-Dateien werden als Download-URLs mitgeliefert, der Bridge-Container
  lädt sie herunter und reicht sie als base64/data-URL an LangGraph weiter.
- **Wichtig**: `GATEWAY_MEDIA_BASE_URL` muss vom AI-Stack-PC aus erreichbar
  sein (gleiches lokales Netzwerk). Im Docker-Setup ggf. `extra_hosts`
  oder `network_mode: host` nötig.

---

## AI-Stack Integration

Der AI-Stack benötigt den `/api/queue/ingest`-Endpoint.
Implementiert in `langgraph-app/queue_ingest.py` (FastAPI Router im api-bridge).

Doku: `docs/deepagent_gateway_ai_stack_integration.md` im ai-stack-Repo.

---

## Tailscale + Service Dashboard

Der Gateway kann sich automatisch im AlphaRavis Service Dashboard (Port 8090)
registrieren — inklusive Tailscale-HTTPS-URL.

**Auf dem ROCK 2A:**

```bash
# Tailscale installieren (einmalig)
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up

# Redirector-IP in .env eintragen
echo "REDIRECTOR_URL=http://192.168.1.100:8090" >> .env

# Registrierungs-Timer aktivieren
sudo cp systemd/deepagent-gateway-register.service /etc/systemd/system/
sudo cp systemd/deepagent-gateway-register.timer /etc/systemd/system/
sudo systemctl enable --now deepagent-gateway-register.timer
```

Danach sendet der Gateway alle 5 Min seine URLs (HTTP + Tailscale HTTPS)
an den Redirector. Im Dashboard erscheint der Eintrag "DeepAgent Gateway" —
anklickbar, immer aktuell.

Der Redirector-Endpoint (`POST /api/register-gateway`) ist in
`service_redirector_server.py` implementiert und speichert die URLs in
`service-dashboard-data/tailscale_service_urls.json`.

---

## ARM64 / SD-Karten-Tipps

- SQLite WAL-Mode (weniger Schreibzyklen)
- Journal-Logs limitieren: `MaxRetentionSec=7day` in `/etc/systemd/journald.conf`
- `noatime` in `/etc/fstab` für SD-Partition
- Optional: `/var/lib/deepagent-gateway` auf tmpfs mounten

## Lizenz

MIT
