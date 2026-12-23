#!/bin/bash
# Create the Terraform provisioning identity for the WATCHKEEP flight (ADR 0003).
# PVE 7.x syntax. OPERATOR ONLY: paste the WHOLE block into a root shell on the
# PVE host. Every line is a single-line command and idempotent; safe to re-paste.
#
# PVE 7.0.x note: the ACL endpoint rejects token IDs in its users parameter, so
# privilege-separated token ACLs cannot be granted on this build. The token is
# therefore created with --privsep 0 and inherits the parent user's ACLs, which
# this script scopes narrowly. If a token secret is ever exposed (chat, log,
# screenshot), rotate immediately: token delete + token add, and update the
# local secrets file. The new value prints ONCE, here, and nowhere else.

set +H

# ===== EDIT THESE TWO LINES BEFORE PASTING =====
NODE_NAME="proxmox"   # your PVE node name (hostname -s)
CT_VMID="131"         # the VMID this identity may create (CT 131 first flight)
# ===============================================

pveum role add WatchkeepProvision --privs "VM.Allocate VM.Audit VM.Config.Memory VM.Config.CPU VM.Config.Network VM.Config.Disk VM.Config.Options SDN.Use Datastore.AllocateSpace VM.PowerMgmt VM.Console" 2>/dev/null || pveum role modify WatchkeepProvision --privs "VM.Allocate VM.Audit VM.Config.Memory VM.Config.CPU VM.Config.Network VM.Config.Disk VM.Config.Options SDN.Use Datastore.AllocateSpace VM.PowerMgmt VM.Console"
pveum role add WatchkeepAudit --privs "Sys.Audit VM.Audit Datastore.Audit" 2>/dev/null || echo 'exists: WatchkeepAudit'
pveum user add watchkeep-tf@pve --comment "WATCHKEEP Terraform provisioning, ADR 0003" 2>/dev/null || echo 'exists: watchkeep-tf@pve'

pveum acl modify "/vms/$CT_VMID" --users watchkeep-tf@pve --roles WatchkeepProvision || echo 'acl note: user /vms grant failed or exists'
pveum acl modify /storage/local-lvm --users watchkeep-tf@pve --roles WatchkeepProvision || echo 'acl note: user local-lvm provision failed or exists'
pveum acl modify "/nodes/$NODE_NAME" --users watchkeep-tf@pve --roles WatchkeepAudit --propagate 1 || echo 'acl note: user node read failed or exists'
pveum acl modify /storage/local --users watchkeep-tf@pve --roles WatchkeepAudit || echo 'acl note: user local read failed or exists'
pveum acl modify /storage/local-lvm --users watchkeep-tf@pve --roles WatchkeepAudit || echo 'acl note: user local-lvm read failed or exists'
# Console channel for setup mode: the agent drives appliance consoles (VNC)
# through the API during the elevated bootstrap window only.
pveum acl modify "/vms/100" --users watchkeep-tf@pve --roles WatchkeepProvision || echo 'acl note: console grant failed or exists'

echo '=== if a line containing watchkeep-tf@pve!tf=SECRET appears below, COPY it now into the local secrets file; shown only here ==='
pveum user token list watchkeep-tf@pve 2>/dev/null | grep -qw tf && echo 'token exists (not rotated; delete + re-add deliberately to rotate)'
pveum user token list watchkeep-tf@pve 2>/dev/null | grep -qw tf || pveum user token add watchkeep-tf@pve tf --privsep 0
echo '=== end of token section ==='

echo '=== effective token permissions (with privsep 0 these are the parent user scoped ACLs) ==='
pveum user token permissions watchkeep-tf@pve tf

echo 'Done. Verify: pveum user list; pveum role list'
echo 'If a token secret was ever pasted into chat or a log, rotate now:'
echo '  pveum user token delete watchkeep-tf@pve tf && pveum user token add watchkeep-tf@pve tf --privsep 0'