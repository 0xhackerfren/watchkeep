#!/bin/bash
# Uptime Kuma install for the WATCHKEEP CT (Debian 12 standard template).
# Non-interactive; idempotent; leaves a done-marker for the agent to poll.
set -x
export DEBIAN_FRONTEND=noninteractive

# Pinned upstream release (verified via git ls-remote on 2026-12-03; 2.5.13 is
# the newest stable tag). Cloning AT the tag keeps the shallow clone usable:
# a depth-1 master clone cannot `git checkout` a tag it does not carry.
KUMA_VERSION="2.5.13"

systemctl disable --now uptime-kuma 2>/dev/null || true

apt-get update -qq
apt-get install -y -qq curl git ca-certificates gnupg

# Node 20 LTS from NodeSource (Debian 12's nodejs 18 is below Kuma's current floor)
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt-get install -y -qq nodejs

rm -rf /opt/uptime-kuma
git clone --depth 1 --branch "${KUMA_VERSION}" https://github.com/louislam/uptime-kuma.git /opt/uptime-kuma
cd /opt/uptime-kuma
npm run setup

cat > /etc/systemd/system/uptime-kuma.service <<'UNIT'
[Unit]
Description=Uptime Kuma availability monitor
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/uptime-kuma
ExecStart=/usr/bin/node server/server.js --host=0.0.0.0 --port=3001
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now uptime-kuma

sleep 3
systemctl is-active uptime-kuma
touch /root/.kuma_done
echo INSTALL_DONE