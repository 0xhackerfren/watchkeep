#!/usr/bin/env bash
# WATCHKEEP in-container installer (runs inside the LXC, as root).
#
# Installs the watchkeep-infra package into /opt/watchkeep/.venv, writes
# the fixture watch systemd unit, and runs a fixture smoke check. No
# live infrastructure is contacted: the service starts in fixture mode.
#
# Source selection, in order:
#   1. WATCHKEEP_SRC pointing at an existing checkout (used by ct/)
#   2. WATCHKEEP_GIT_URL git clone (placeholder below; edit before use)

set -euo pipefail

# --- EDIT ME -----------------------------------------------------------
# Placeholder clone URL. Replace with the real public repository URL
# before running this script outside a local checkout.
WATCHKEEP_GIT_URL="${WATCHKEEP_GIT_URL:-https://github.com/0xhackerfren/watchkeep.git}"
# -----------------------------------------------------------------------

APP_DIR="/opt/watchkeep"
VENV_DIR="${APP_DIR}/.venv"
SRC_DIR="${WATCHKEEP_SRC:-}"
JOURNAL_DIR="/var/lib/watchkeep"

msg_info() { printf '[INFO] %s\n' "$*"; }
msg_ok() { printf '[OK] %s\n' "$*"; }
die() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }

install_packages() {
  msg_info "Installing system packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y python3-venv git curl
}

prepare_source() {
  if [[ -n "${SRC_DIR}" && -d "${SRC_DIR}/src/watchkeep" ]]; then
    msg_info "Using local source tree: ${SRC_DIR}"
    return 0
  fi
  local clone_dir
  clone_dir="$(mktemp -d)"
  msg_info "Cloning ${WATCHKEEP_GIT_URL} into ${clone_dir}"
  git clone --depth 1 "${WATCHKEEP_GIT_URL}" "${clone_dir}/watchkeep"
  SRC_DIR="${clone_dir}/watchkeep"
}

install_watchkeep() {
  msg_info "Creating virtualenv in ${VENV_DIR}"
  mkdir -p "${APP_DIR}" "${JOURNAL_DIR}"
  python3 -m venv "${VENV_DIR}"
  "${VENV_DIR}/bin/pip" install --upgrade pip
  "${VENV_DIR}/bin/pip" install "${SRC_DIR}[mcp]"
  msg_ok "watchkeep installed"
}

write_systemd_unit() {
  msg_info "Writing systemd unit"
  cat > /etc/systemd/system/watchkeep.service <<'UNIT'
[Unit]
Description=WATCHKEEP fixture observation loop
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Environment=WATCHKEEP_MODE=fixture
Environment=WATCHKEEP_JOURNAL=/var/lib/watchkeep/journal.jsonl
ExecStart=/opt/watchkeep/.venv/bin/watchkeep watch --output /var/lib/watchkeep/journal.jsonl
Restart=on-failure
RestartSec=30
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/watchkeep

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable watchkeep.service
  msg_ok "Unit enabled (fixture mode; not started by the installer)"
}

smoke_check() {
  msg_info "Running fixture smoke check"
  "${VENV_DIR}/bin/watchkeep" snapshot
  msg_ok "Fixture smoke check passed"
}

main() {
  [[ "${EUID:-$(id -u)}" -eq 0 ]] || die "Run as root inside the container."
  install_packages
  prepare_source
  install_watchkeep
  write_systemd_unit
  smoke_check
}

main "$@"
