#!/bin/bash
# Bootstrap WATCHKEEP write identities on the Proxmox host (ADR 0002).
#
# RUN BY THE OPERATOR ONLY, as root, on the PVE node itself (SSH or host console).
# Never run by an agent session, never over a network API from an agent.
#
# Creates:
#   watchkeep-exec@pve + WatchkeepBackup role + vzdump token  (backup-only executor)
#   watchkeep-tf@pve   + WatchkeepProvision role + tf token   (gated Terraform apply)
# and grants the existing read-only WatchkeepAudit role where both need reads.
#
# Each token secret is printed to THIS TERMINAL exactly once and saved nowhere.
# The operator copies them into their secret store / gitignored secrets files.
#
# Usage:
#   ./bootstrap_identities.sh <backup-storage-name> [node-name]
# Example:
#   ./bootstrap_identities.sh watchkeep-backup proxmox
#
# Idempotent: re-running re-asserts ACLs but never rotates existing tokens
# (rotating means removing and re-adding a token, which is a deliberate act).
set -euo pipefail

BACKUP_STORAGE="${1:-}"
NODE="${2:-$(hostname -s)}"

if [[ -z "$BACKUP_STORAGE" ]]; then
  echo "usage: $0 <backup-storage-name> [node-name]" >&2
  exit 2
fi
if [[ "$BACKUP_STORAGE" == "local" || "$BACKUP_STORAGE" == "local-lvm" ]]; then
  echo "refusing: backup storage must be network storage, not '$BACKUP_STORAGE'" >&2
  exit 2
fi

# Preflight: the backup storage must already exist, else the executor fails later anyway.
if ! pvesm status | awk 'NR>1 {print $1}' | grep -qx "$BACKUP_STORAGE"; then
  echo "refusing: storage '$BACKUP_STORAGE' does not exist on this node." >&2
  echo "Create the CIFS/NFS backup storage in Datacenter -> Storage first (ADR 0002 exception)." >&2
  exit 2
fi

grant_executor_acls() {
  local token="$1" backup="$2"
  pveum aclmod /vms/100 --users "$token" --roles WatchkeepBackup
  pveum aclmod /vms/110 --users "$token" --roles WatchkeepBackup
  pveum aclmod "/storage/$backup" --users "$token" --roles WatchkeepBackup
}

grant_tf_acls() {
  local token="$1" node="$2"
  pveum aclmod /vms/131 --users "$token" --roles WatchkeepProvision
  pveum aclmod /storage/local-lvm --users "$token" --roles WatchkeepProvision
  pveum aclmod "/nodes/$node" --users "$token" --roles WatchkeepAudit --propagate 1
  pveum aclmod /storage/local --users "$token" --roles WatchkeepAudit
  pveum aclmod /storage/local-lvm --users "$token" --roles WatchkeepAudit
}

echo "== Creating roles =="
pveum role add WatchkeepBackup --privs "VM.Backup Datastore.AllocateSpace Datastore.Audit" 2>/dev/null \
  || echo "exists: WatchkeepBackup"
pveum role add WatchkeepProvision --privs "VM.Allocate VM.Audit Datastore.AllocateSpace" 2>/dev/null \
  || echo "exists: WatchkeepProvision"
pveum role add WatchkeepAudit --privs "Sys.Audit VM.Audit Datastore.Audit" 2>/dev/null \
  || echo "exists: WatchkeepAudit (observer role, kept as-is)"

echo "== Creating users (passwordless; tokens only) =="
pveum user add watchkeep-exec@pve --comment "WATCHKEEP backup executor, ADR 0002" 2>/dev/null \
  || echo "exists: watchkeep-exec@pve"
pveum user add watchkeep-tf@pve --comment "WATCHKEEP Terraform provisioning, ADR 0002" 2>/dev/null \
  || echo "exists: watchkeep-tf@pve"

echo "== Executor user ACLs =="
grant_executor_acls "watchkeep-exec@pve" "$BACKUP_STORAGE"

echo "== Terraform user ACLs =="
grant_tf_acls "watchkeep-tf@pve" "$NODE"

echo "== Executor token =="
if pveum token list watchkeep-exec@pve 2>/dev/null | grep -q "vzdump"; then
  echo "exists: token watchkeep-exec@pve!vzdump (NOT rotated; remove+re-add deliberately to rotate)"
else
  echo ""
  echo "=============================================================="
  echo "COPY NOW, shown only here, never stored by this script:"
  pveum token add watchkeep-exec@pve vzdump --privsep 1
  echo "=============================================================="
fi
grant_executor_acls "watchkeep-exec@pve!vzdump" "$BACKUP_STORAGE"

echo "== Terraform token =="
if pveum token list watchkeep-tf@pve 2>/dev/null | grep -q " tf "; then
  echo "exists: token watchkeep-tf@pve!tf (NOT rotated; remove+re-add deliberately to rotate)"
else
  echo ""
  echo "=============================================================="
  echo "COPY NOW, shown only here, never stored by this script:"
  pveum token add watchkeep-tf@pve tf --privsep 1
  echo "=============================================================="
fi
grant_tf_acls "watchkeep-tf@pve!tf" "$NODE"

echo ""
echo "== Done. Verify with: =="
echo "  pveum user list; pveum role list; pveum aclmod /vms/131"
echo "Next: run docs/RBAC.md 'Negative tests' from a separate test client, then docs/TEST_FLIGHT.md step 2."