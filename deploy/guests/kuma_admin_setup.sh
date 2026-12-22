#!/bin/bash
# Create the WATCHKEEP admin account in Uptime Kuma 2.5.13 (first-run setup).
# Runs INSIDE the Kuma CT. Flow per the deployed server source:
#   1. POST /setup-database {"dbConfig":{"type":"sqlite"}} when needSetup
#   2. wait for the full app to come back up (systemd restart)
#   3. raw Engine.IO polling: handshake -> namespace connect ->
#      event "setup" with ack id -> read the ack reply
# The generated password never appears in any session output: it is written
# to /root/.kuma_admin (mode 600) only. The operator pulls that file into
# gitignored secrets/kuma.env over the tunnel.
# Idempotent: exits cleanly when the account already exists.
set -eu

if [ -f /root/.kuma_admin ]; then
    echo "ALREADY_EXISTS"
    exit 0
fi

if ! python3 -c "import requests" >/dev/null 2>&1; then
    apt-get install -y -qq python3-pip >/dev/null
    python3 -m pip install --quiet --break-system-packages requests >/dev/null
fi

# Wait for a coherent setup-database answer; choose sqlite when the DB is
# missing. After a fresh DB reset this build boots a mini server that only
# serves this endpoint, so both answers need waiting for.
DB_INIT_REQUESTED=0
for i in $(seq 1 90); do
    INFO=$(curl -s --max-time 4 http://127.0.0.1:3001/setup-database-info || true)
    case "$INFO" in
        *'"needSetup":true'*)
            curl -s -X POST -H 'Content-Type: application/json' \
                -d '{"dbConfig":{"type":"sqlite"}}' http://127.0.0.1:3001/setup-database >/dev/null
            echo "DB_INIT_REQUESTED"
            DB_INIT_REQUESTED=1
            break
            ;;
        *'"needSetup":false'*)
            echo "DB_ALREADY_READY"
            DB_INIT_REQUESTED=0
            break
            ;;
        *) sleep 2 ;;
    esac
done
if [ "$DB_INIT_REQUESTED" -eq 1 ]; then
    # The server exits after DB init and systemd restarts it into full mode.
    sleep 5
fi

# Wait for a listening server whose root no longer redirects to setup-database.
for i in $(seq 1 90); do
    CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 http://127.0.0.1:3001/ || true)
    LOC=$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 4 http://127.0.0.1:3001/ || true)
    case "$LOC" in
        *setup-database*) sleep 2 ;;
        "")
            case "$CODE" in
                200) break ;;
                *) sleep 2 ;;
            esac
            ;;
        *) break ;;
    esac
done

PW=$(python3 -c "import secrets; print(secrets.token_urlsafe(18))")
export PW

python3 - <<'PYEOF'
import json
import os
import time

import requests

BASE = "http://127.0.0.1:3001"


def engine_get(session, sid):
    """One long poll; returns engine.io packets split on the \\x1e separator."""
    response = session.get(
        f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}", timeout=35)
    if not response.text:
        return []
    return response.text.split("\x1e")


session = requests.Session()

# 1. handshake
handshake = session.get(f"{BASE}/socket.io/?EIO=4&transport=polling", timeout=10)
if handshake.status_code != 200:
    raise SystemExit(f"handshake failed: {handshake.status_code}")
open_packet = handshake.text[handshake.text.find("{"):]
info = json.loads(open_packet)
sid = info["sid"]
print("handshake ok, sid acquired")

# 2. namespace connect ("40")
session.post(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}", data="40", timeout=10)
deadline = time.time() + 30
connected = False
while time.time() < deadline and not connected:
    for packet in engine_get(session, sid):
        if packet.startswith("40"):
            connected = True
if not connected:
    raise SystemExit("namespace connect not acknowledged")
print("namespace connected")

# 3. emit "setup" with an ack id (42<ackid>[...])
payload = json.dumps(["setup", "watchkeep", os.environ["PW"]], separators=(",", ":"))
session.post(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}",
             data=f"421{payload}", timeout=10)
print("setup event sent")

# 4. read packets until the ack (43<ackid>[...]) arrives; short polls in a
# few rounds, replying to server pings, exactly like the working probe.
ack = None
for round_no in range(4):
    body = session.get(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}",
                       timeout=35).text
    for packet in body.split("\x1e"):
        if packet == "2":
            session.post(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}",
                         data="3", timeout=10)
        elif packet.startswith("431"):
            ack = json.loads(packet[3:])
    if ack is not None:
        break
if ack is None:
    raise SystemExit("setup ack never arrived")
if isinstance(ack, list) and ack:
    ack = ack[0]
if not ack.get("ok"):
    raise SystemExit(f"setup refused: {ack}")
print("SETUP_OK")
PYEOF

umask 077
printf 'KUMA_ADMIN_USER=watchkeep\nKUMA_ADMIN_PASSWORD=%s\n' "$PW" > /root/.kuma_admin
sha256sum /root/.kuma_admin | cut -c1-16
echo "ADMIN_CREATED"
