#!/bin/bash
# WATCHKEEP one-time host setup: identities, host shim, agent access,
# and the Tailscale subnet-router container phase, in that order.
#
# Run once as root on the Proxmox host from a repository checkout:
#   deploy/pve/watchkeep_setup.sh <backup-storage> [node-name]
#
# Each phase delegates to the existing phase installer (idempotent), so
# this script adds no new host logic of its own beyond ordering and the
# Tailscale container phase. After this single run the agent works
# through the shim, executor, and MCP surfaces; the only remaining
# operator acts are secret entry and tailnet route approval.
set -eu

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SHIM_PATH=/usr/local/bin/watchkeep-shim

BACKUP_STORAGE="${1:-}"
NODE_NAME="${2:-$(hostname)}"
if [ -z "$BACKUP_STORAGE" ]; then
    echo "usage: $0 <backup-storage> [node-name] (backup storage name is required)" >&2
    exit 2
fi

echo "=== 1/4: identities (service users, roles, pool, scoped tokens) ==="
"$ROOT/deploy/pve/bootstrap_identities.sh" "$BACKUP_STORAGE" "$NODE_NAME"

echo "=== 2/4: host shim dispatcher and forced-command key ==="
sh "$ROOT/deploy/host/watchkeep_shim_install.sh"

echo "=== 3/4: agent API access (readwrite MCP surface token) ==="
sh "$ROOT/deploy/host/agent_access_bootstrap.sh"

echo "=== 4/4: Tailscale subnet-router container ==="
TS_CT="${WATCHKEEP_TAILSCALE_CT:-130}"
if pct status "$TS_CT" >/dev/null 2>&1; then
    pct set "$TS_CT" -dev0 /dev/net/tun || true
    pct set "$TS_CT" -features nesting=1,keyctl=1 || true

    TS_ROUTES="${WATCHKEEP_TAILSCALE_ROUTES:-}"
    if [ -z "$TS_ROUTES" ]; then
        printf 'Tailscale CIDR routes to advertise (comma list, Enter to skip): '
        read -r TS_ROUTES || true
    fi

    if [ -n "$TS_ROUTES" ]; then
        TS_AUTHKEY=""
        printf 'Tailscale auth key (Enter to skip if guest already enrolled): '
        read -s TS_AUTHKEY || true
        printf '\n'
        if [ -n "$TS_AUTHKEY" ]; then
            tmp="$(mktemp)"
            chmod 600 "$tmp"
            printf '%s' "$TS_AUTHKEY" > "$tmp"
            pct push "$TS_CT" "$tmp" /root/.watchkeep-tailscale-authkey
            pct exec "$TS_CT" -- chmod 600 /root/.watchkeep-tailscale-authkey
            rm -f "$tmp"
            unset TS_AUTHKEY
        fi
        printf '{"op":"ct.guest-exec","params":{"vmid":"%s","recipe":"tailscale-setup","routes":"%s"}}\n' \
            "$TS_CT" "$TS_ROUTES" | "$SHIM_PATH"
    fi

    printf '{"op":"ct.guest-exec","params":{"vmid":"%s","recipe":"tailscale-status"}}\n' \
        "$TS_CT" | "$SHIM_PATH" || true
else
    echo "CT $TS_CT not present; skipping Tailscale phase (create it via Terraform or the executor, then re-run)."
fi

cat <<'EOF'
=== done: remaining operator steps (secrets and approvals only) ===
1. Store printed tokens in gitignored secrets/ on the agent workstation:
   - observer token/endpoint in secrets/observer.env
   - agent token in secrets/proxmox_agent.env
   - Tailscale monitor credential (OAuth devices:core:read preferred):
     WATCHKEEP_TAILSCALE_API_TOKEN=<load-from-secret-store>
2. Approve advertised routes in the Tailscale admin console
   (Machines -> select the router -> Subnet routes).
3. Dedicated segment (for example a pentesting VLAN) is built in pfSense
   via the pfSense shim ops vlan.add and interface.add, then CT second
   NIC via host shim ct.set net1, then re-run the tailscale-setup recipe
   for that CIDR.
EOF
