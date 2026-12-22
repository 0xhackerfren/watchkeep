#!/bin/sh
# ==========================================================================
# WATCHKEEP agent bootstrap: grant the agent full Proxmox API authority.
#
# ONE-TIME paste on the PVE host shell. Creates:
#   1. user   watchkeep-agent@pve        (the agent's identity)
#   2. role   WatchkeepFull             (full guest/storage/pool authority)
#   3. ACL    /                         (realm-wide: the agent administers all)
#   4. token  watchkeep-agent@pve!agent (privsep=0: carries the user's rights)
#
# The token secret is printed in the output - copy it into the agent's secret
# store. Re-running prints it again while the token exists.
# ==========================================================================
set -eu

if [ "${1:-}" = "--rotate" ]; then
    pveum user token remove watchkeep-agent@pve!agent 2>/dev/null || true
    echo "token removed; regenerating below"
fi

pveum user add watchkeep-agent@pve --comment "WATCHKEEP autonomous agent" 2>/dev/null || echo "user exists"
# NOTE: VM.Monitor is not a valid privilege on PVE 9.2 (creation fails 400
# and the old 2>/dev/null fallback hid it for months). Converge instead:
# add, or modify privs if the role already exists.
PRIVS="Datastore.AllocateSpace Datastore.AllocateTemplate Datastore.Audit Pool.Allocate Pool.Audit Realm.Allocate SDN.Use Sys.Audit Sys.Console Sys.Modify User.Modify VM.Allocate VM.Audit VM.Clone VM.Config.CPU VM.Config.Cloudinit VM.Config.Disk VM.Config.HWType VM.Config.Memory VM.Config.Network VM.Config.Options VM.Console VM.Migrate VM.PowerMgmt VM.Snapshot VM.Snapshot.Rollback"
pveum role add WatchkeepFull --privs "$PRIVS" 2>/dev/null || pveum role modify WatchkeepFull --privs "$PRIVS"
pveum acl modify / --users watchkeep-agent@pve --roles WatchkeepFull 2>/dev/null || echo "acl exists"

echo "=== token state ==="
pveum user token list 2>/dev/null | grep "watchkeep-agent@pve!agent" || echo "no token yet"
echo "=== creating the API token (the secret appears in the output below) ==="
pveum user token add watchkeep-agent@pve agent --privsep 0 2>/dev/null || echo "(token already exists: rotate with $0 --rotate)"
echo "=== done: copy the Full Token / secret value above ==="
