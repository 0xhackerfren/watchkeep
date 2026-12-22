#!/usr/bin/env bash
# WATCHKEEP Proxmox VE LXC creation script.
#
# Follows the community-scripts pattern: build a small Debian container,
# push the in-container installer, then run it. Run this on the Proxmox
# host (or in the ProxmoxVE shell), not inside the new container.
#
# Usage:
#   ./ct/watchkeep.sh [CTID]
# Environment overrides:
#   WATCHKEEP_CTID          container id when no argument is given
#   WATCHKEEP_SRC           source tree the installer runs from (default: repo root)

set -euo pipefail

APP="watchkeep"
DEFAULT_CTID="${WATCHKEEP_CTID:-3007}"
OS_TEMPLATE="debian-12-standard_12.12-1_amd64.tar.zst"
HOSTNAME_CT="watchkeep"
DISK_GB="8"
RAM_MB="1024"
CORES="1"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_SCRIPT="${REPO_ROOT}/install/watchkeep-install.sh"
SRC_DIR="${WATCHKEEP_SRC:-${REPO_ROOT}}"

CTID="${1:-${DEFAULT_CTID}}"

msg_info() { printf '\033[1;34m[INFO] %s\033[0m\n' "$*"; }
msg_ok() { printf '\033[1;32m[OK] %s\033[0m\n' "$*"; }
msg_err() { printf '\033[1;31m[ERROR] %s\033[0m\n' "$*" >&2; }

die() {
  msg_err "$*"
  exit 1
}

check_host_tools() {
  command -v pct >/dev/null 2>&1 || die "pct not found. Run this on a Proxmox VE host."
  [[ -f "${INSTALL_SCRIPT}" ]] || die "Installer missing: ${INSTALL_SCRIPT}"
}

find_template() {
  local template=""
  template="$(pveam list local 2>/dev/null | awk -v t="${OS_TEMPLATE}" '$2 ~ t {print $2; exit}')"
  if [[ -z "${template}" ]]; then
    template="$(find /var/lib/vz/template/cache -maxdepth 1 -name "${OS_TEMPLATE}" 2>/dev/null | head -n 1)"
  fi
  if [[ -z "${template}" ]]; then
    die "Debian 12 template ${OS_TEMPLATE} not found. Download it first: pveam update; pveam download local ${OS_TEMPLATE}"
  fi
  printf '%s' "${template}"
}

create_container() {
  local template="$1"
  msg_info "Creating LXC ${CTID} (${HOSTNAME_CT}) from ${template}"
  pct create "${CTID}" "${template}" \
    --hostname "${HOSTNAME_CT}" \
    --cores "${CORES}" \
    --memory "${RAM_MB}" \
    --rootfs local-lvm:${DISK_GB} \
    --net0 name=eth0,bridge=vmbr0,ip=dhcp \
    --unprivileged 1 \
    --start 1
  msg_ok "Container ${CTID} created and started"
}

install_into_container() {
  msg_info "Pushing installer into container ${CTID}"
  pct push "${CTID}" "${INSTALL_SCRIPT}" /root/watchkeep-install.sh --perms 0755
  if [[ -d "${SRC_DIR}/src/watchkeep" ]]; then
    pct push "${CTID}" "${SRC_DIR}" /root/watchkeep-src --recursive || true
  fi
  msg_info "Running installer inside container ${CTID}"
  pct exec "${CTID}" -- bash -lc "WATCHKEEP_SRC=/root/watchkeep-src bash /root/watchkeep-install.sh"
  msg_ok "Installer finished"
}

print_next_steps() {
  local ip=""
  ip="$(pct exec "${CTID}" -- hostname -I 2>/dev/null | awk '{print $1}')" || ip=""
  cat <<EOF

${APP} is installed in container ${CTID}.
Container IP: ${ip:-unknown (check: pct exec ${CTID} -- hostname -I)}

Next steps:
1. SSH to the container and review the fixture smoke output:
     ssh root@${ip:-<container-ip>}
     /opt/watchkeep/.venv/bin/watchkeep snapshot
2. Point MCP at this container by running the server over SSH stdio, for
   example in your MCP client config:
     command: ssh
     args: ["root@${ip:-<container-ip>}", "/opt/watchkeep/.venv/bin/watchkeep-mcp"]
   Set WATCHKEEP_MODE=fixture there first; live mode needs secrets.
3. Journal: /var/lib/watchkeep/journal.jsonl in the container.
4. Service: systemctl status watchkeep (fixture watch loop).

EOF
}

main() {
  check_host_tools
  if pct status "${CTID}" >/dev/null 2>&1; then
    die "Container ${CTID} already exists. Pick another id or destroy it first."
  fi
  local template
  template="$(find_template)"
  create_container "${template}"
  install_into_container
  print_next_steps
}

main "$@"
