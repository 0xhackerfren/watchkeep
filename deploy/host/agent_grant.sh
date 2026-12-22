#!/bin/sh
# ==========================================================================
# WATCHKEEP initial setup - run ONCE on the PVE host shell.
#
# Grants the WATCHKEEP agent:
#   1. user   watchkeep-agent@pve        (the agent's identity)
#   2. role   WatchkeepFull             (full guest/storage/pool authority)
#   3. ACL    /                         (the agent administers the whole node)
#   4. token  watchkeep-agent@pve!agent (privsep=0: carries the user's rights)
#
# The Full Token appears in the output exactly once - copy it into the
# agent's secret store (secrets/proxmox_agent.env). The agent then builds
# and maintains the entire fleet from the fleet manifest, through the MCP.
#
# Idempotent: safe to re-run; the token secret re-prints while it exists.
# ==========================================================================
set -eu

pveum user add watchkeep-agent@pve --comment "WATCHKEEP autonomous agent" 2>/dev/null \
    || echo "user exists"
pveum role add WatchkeepFull --privs "Datastore.AllocateSpace Datastore.AllocateTemplate Datastore.Audit Pool.Allocate Pool.Audit Realm.Allocate SDN.Use Sys.Audit Sys.Console Sys.Modify User.Modify VM.Allocate VM.Audit VM.Clone VM.Config.CPU VM.Config.Cloudinit VM.Config.Disk VM.Config.HWType VM.Config.Memory VM.Config.Network VM.Config.Options VM.Console VM.Migrate VM.Monitor VM.PowerMgmt VM.Snapshot VM.Snapshot.Rollback" \
    2>/dev/null || echo "role exists"
pveum acl modify / --users watchkeep-agent@pve --roles WatchkeepFull 2>/dev/null \
    || echo "acl exists"

echo "=== token ==="
pveum user token list 2>/dev/null | grep "watchkeep-agent@pve!agent" \
    || pveum user token add watchkeep-agent@pve agent --privsep 0
echo "=== end of token output - the Full Token value is the agent's credential ==="
echo "WATCHKEEP_AGENT_GRANT_DONE"
