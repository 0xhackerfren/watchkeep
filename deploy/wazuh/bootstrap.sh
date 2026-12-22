#!/usr/bin/env bash
# Run only INSIDE a fresh Wazuh VM, never on Proxmox or pfSense.
set -euo pipefail
mode="${1:---plan}"
case "$mode" in --plan|--download|--install) ;; *) echo 'Use --plan, --download or --install' >&2; exit 2 ;; esac
printf '%s\n' 'Wazuh all-in-one: manager + indexer + dashboard, dedicated Ubuntu 24.04 VM.' \
  'Plan: 4 vCPU, 8 GiB fixed RAM, 80 GiB disk, one Servers network adapter.' \
  'Installer: https://packages.wazuh.com/4.14/wazuh-install.sh' \
  'No hypervisor, bridge, firewall or Suricata changes are performed by this wrapper.'
if [[ "$mode" == --plan ]]; then exit 0; fi
if [[ ! -r /etc/os-release ]]; then echo 'Linux VM required' >&2; exit 1; fi
. /etc/os-release
if [[ "${ID:-}" != ubuntu || "${VERSION_ID:-}" != 24.04 ]]; then
  echo 'This bootstrap is scoped to a fresh Ubuntu 24.04 VM.' >&2; exit 1
fi
if command -v pveversion >/dev/null 2>&1 || [[ -d /etc/pve ]]; then
  echo 'Refusing to run on a Proxmox hypervisor.' >&2; exit 1
fi
if [[ -d /var/ossec || -d /etc/wazuh-indexer || -d /etc/wazuh-dashboard ]]; then
  echo 'Existing Wazuh installation detected; use the documented upgrade/recovery workflow.' >&2; exit 1
fi
if (( $(getconf _NPROCESSORS_ONLN) < 4 )); then echo 'At least 4 vCPU required.' >&2; exit 1; fi
ram_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if (( ram_kb < 7340032 )); then echo 'Assign 8 GiB RAM before installation.' >&2; exit 1; fi
free_kb=$(df -Pk /var | awk 'NR==2 {print $4}')
if (( free_kb < 52428800 )); then echo 'At least 50 GiB free on the /var filesystem required.' >&2; exit 1; fi
umask 077
mkdir -p "$HOME/watchkeep-wazuh-install"
cd "$HOME/watchkeep-wazuh-install"
if [[ "$mode" == --download ]]; then
  curl --fail --silent --show-error --proto '=https' --tlsv1.2 \
    https://packages.wazuh.com/4.14/wazuh-install.sh -o wazuh-install.sh
  chmod 600 wazuh-install.sh
  sha256sum wazuh-install.sh
  echo 'Downloaded only. Review this installer, then run this wrapper with --install as root.'
  exit 0
fi
if (( EUID != 0 )); then echo 'Run --install from a root shell inside the dedicated VM.' >&2; exit 1; fi
if [[ ! -f wazuh-install.sh || -L wazuh-install.sh ]]; then
  echo 'First run --download as this same account, review the installer, then run --install.' >&2; exit 1
fi
bash ./wazuh-install.sh -a
echo 'Save installer credentials privately. Protect wazuh-install-files.tar; it contains secrets.'
echo 'Next: restrict ports, install CA trust, enroll endpoints, configure retention and test ingestion.'
