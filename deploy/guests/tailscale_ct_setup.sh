#!/bin/bash
# Tailscale subnet-router setup for the dedicated unprivileged LXC.
# Runs inside the guest (docs/TAILSCALE.md). Idempotent.
#
# Prerequisites on the Proxmox host: /dev/net/tun passthrough and
# features nesting=1,keyctl=1 on the container, then a full restart.
#
# Operator-supplied values (never baked in, never committed):
#   WATCHKEEP_TAILSCALE_ROUTES   comma-separated CIDRs to advertise,
#                                narrowest approved segment only,
#                                example: 192.168.10.0/24
#   WATCHKEEP_TAILSCALE_AUTHKEY  tagged auth key from the secret store
#   WATCHKEEP_TAILSCALE_HOSTNAME optional, default: tailscale
set -eu
export DEBIAN_FRONTEND=noninteractive

: "${WATCHKEEP_TAILSCALE_ROUTES:?set WATCHKEEP_TAILSCALE_ROUTES to the approved CIDRs to advertise}"
: "${WATCHKEEP_TAILSCALE_AUTHKEY:?set WATCHKEEP_TAILSCALE_AUTHKEY from the secret store}"
export TS_AUTHKEY="$WATCHKEEP_TAILSCALE_AUTHKEY"
WATCHKEEP_TAILSCALE_HOSTNAME="${WATCHKEEP_TAILSCALE_HOSTNAME:-tailscale}"

if [ ! -e /dev/net/tun ]; then
    echo "error: /dev/net/tun is missing; add device passthrough on the Proxmox host first" >&2
    exit 1
fi

# IP forwarding is per-container network namespace; persist it in the guest.
cat > /etc/sysctl.d/99-tailscale.conf <<'EOF'
net.ipv4.ip_forward = 1
net.ipv6.conf.all.forwarding = 1
EOF
sysctl -p /etc/sysctl.d/99-tailscale.conf

if ! command -v tailscale >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq curl ethtool
    . /etc/os-release
    curl -fsSL "https://pkgs.tailscale.com/stable/debian/${VERSION_CODENAME}.noarmor.gpg" \
        -o /usr/share/keyrings/tailscale-archive-keyring.gpg
    curl -fsSL "https://pkgs.tailscale.com/stable/debian/${VERSION_CODENAME}.tailscale-keyring.list" \
        -o /etc/apt/sources.list.d/tailscale.list
    apt-get update -qq
    apt-get install -y -qq tailscale
fi

# UDP GRO forwarding tuning (throughput only; harmless if refused in a CT).
ethtool -K eth0 rx-udp-gro-forwarding on rx-gro-list off >/dev/null 2>&1 || true

systemctl enable --now tailscaled

# No exit node. Routes are advertised here and enabled by the operator in
# the admin console; accepting other routes stays off on the router itself.
tailscale up \
    --hostname="$WATCHKEEP_TAILSCALE_HOSTNAME" \
    --advertise-routes="$WATCHKEEP_TAILSCALE_ROUTES" \
    --accept-routes=false

echo "tailscale is up; approve the advertised routes in the admin console,"
echo "then verify with: tailscale status"
