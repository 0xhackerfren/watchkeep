#!/bin/bash
# Verify the WATCHKEEP Kuma admin credentials by logging in. Runs inside the
# CT; reads /root/.kuma_admin; prints only PASS/FAIL, never the secret.
set -eu

USER_LINE=$(grep '^KUMA_ADMIN_USER=' /root/.kuma_admin | cut -d= -f2)
PW_LINE=$(grep '^KUMA_ADMIN_PASSWORD=' /root/.kuma_admin | cut -d= -f2-)
export USER_LINE PW_LINE

python3 - <<'PYEOF'
import json
import os

import requests

BASE = "http://127.0.0.1:3001"
session = requests.Session()

handshake = session.get(f"{BASE}/socket.io/?EIO=4&transport=polling", timeout=10)
info = json.loads(handshake.text[handshake.text.find("{"):])
sid = info["sid"]
session.post(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}", data="40", timeout=10)
session.get(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}", timeout=35)

payload = json.dumps(["login", {"username": os.environ["USER_LINE"],
                                "password": os.environ["PW_LINE"],
                                "token": ""}], separators=(",", ":"))
session.post(f"{BASE}/socket.io/?EIO=4&transport=polling&sid={sid}",
             data=f"421{payload}", timeout=10)

ack = None
for _ in range(4):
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
    print("LOGIN_FAIL: no ack")
    raise SystemExit(1)
if isinstance(ack, list) and ack:
    ack = ack[0]
if ack.get("ok"):
    print("LOGIN_PASS")
else:
    print(f"LOGIN_FAIL: {ack.get('msg', 'unknown')}")
    raise SystemExit(1)
PYEOF
