#!/bin/bash
# Wazuh MANAGER-ONLY install on Debian 12 (the lab-sized SIEM stage).
# The indexer/dashboard arrive with the node's RAM upgrade (the staged design
# recorded in docs/RECONCILIATION.md). The manager gives: log ingestion,
# rules engine, alerting, agent enrollment.
set -eu
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq curl gnupg apt-transport-https

curl -s https://packages.wazuh.com/key/GPG-KEY-WAZUH \
    | gpg --dearmor > /usr/share/keyrings/wazuh.gpg
echo "deb [signed-by=/usr/share/keyrings/wazuh.gpg] https://packages.wazuh.com/4.x/apt/ stable main" \
    > /etc/apt/sources.list.d/wazuh.list
apt-get update -qq
apt-get install -y -qq wazuh-manager

systemctl enable --now wazuh-manager
systemctl status wazuh-manager --no-pager | head -4
echo "WAZUH_MANAGER_DONE"
