# WATCHKEEP stack setup: desktop, Proxmox, pfSense, Wazuh

Updated November 24, 2026. Physical Proxmox/pfSense cutover is operator-reported complete. pfREST 2.11_1 is operator-reported installed on pfSense CE 2.9.2. A key has been saved privately. Live adapter connectivity, desktop installation and Wazuh deployment are not yet verified.

| Component | Placement | Responsibility | Current next step |
|---|---|---|---|
| pfSense | Existing Proxmox VM | Routing, segmentation and firewalling | Finish scoped API access and desktop TLS test |
| Suricata | Keep in pfSense VM | Existing network IDS/IPS visibility | Verify inspected interfaces and EVE forwarding options |
| Wazuh | New dedicated Ubuntu VM | Endpoint collection, log analysis, indexer, dashboard | Confirm host capacity, create VM, install and enroll desktop |
| WATCHKEEP | Main Windows desktop initially | Read-only inventory, API diagnostics, evidence and agent tools | Run PowerShell setup and source connection tests |
| Proxmox | Existing host | VM/node/storage telemetry | Create dedicated audit user and privilege-separated token |
| NAS / off-host backup | Later independent storage target | Recovery and retention | Select target and perform an actual restore |

## Hardware planning and roadmap

Continue using the existing desktop-class Proxmox host. Check the [hardware strategy](HARDWARE_STRATEGY.md) before Wazuh/NVR allocations or purchases; 64–128 GiB RAM, a separate NAS/firewall and faster networking are conditional upgrades. The [project definition](PROJECT_DEFINITION.md) places this bootstrap in phase 1, followed by one supervised local runtime in phase 2. No hardware or service deployment is implied by these specs.

## Proxmox GUI setup now

1. Confirm management address from the Proxmox GUI, not from a historical subnet assumption. Record host CPU/RAM/storage and VM allocations privately. The API URL is the same management hostname/IP with port 8006.
2. **Datacenter → Permissions → Users → Add**: create `watchkeep@pve` in the Proxmox VE authentication realm. Keep it out of admin groups.
3. **Datacenter → Permissions → Roles → Create**: `WatchkeepAudit` with `Sys.Audit`, `VM.Audit`, `Datastore.Audit`. Do not grant console, power, configuration or storage allocation privileges.
4. **Permissions → Add → User Permission**: assign `WatchkeepAudit` to that user at `/` with propagation for this single-host homelab inventory. This is broad read-only visibility; use narrower paths when splitting services/tenants later.
5. **API Tokens → Add**: choose `watchkeep@pve`, token ID `observer`, privilege separation enabled. Save the one-time secret privately.
6. **Permissions → Add → API Token Permission**: assign the same role at `/` with propagation to `watchkeep@pve!observer`. Both parent and token permissions are required. No root token.
7. Export the public Proxmox cluster CA through your trusted admin path, validate its fingerprint, then run the Windows source test. The client expects `watchkeep@pve!observer=SECRET` at the hidden prompt.
8. Check node, VM and storage results against the GUI. A 200 response containing an empty VM list can reflect missing permissions. For an independent write-denial test, use only a disposable test VM and a separate operator test client; WATCHKEEP itself has no write methods.

See [RBAC](RBAC.md) for scope and token revocation checks. Proxmox references: [API](https://pve.proxmox.com/wiki/Proxmox_VE_API), [user/token management](https://pve.proxmox.com/pve-docs/pveum.1.html).

## pfSense API access correction

pfREST's allowed-interface setting refers to the **destination local interface IP** accepting the request. Select an interface address matching the URL the desktop will use. Restrict the desktop's **source** address using firewall and API access-list rules. Do not enable WAN API exposure. Keep read-only mode enabled. API keys inherit the creator's privileges; use a dedicated API user for the deployed identity.

## Recommended order

1. [Windows bootstrap](../deploy/windows/README.md): fixture run, then `connect pfsense` and `connect proxmox` with trusted certificates.
2. Confirm host capacity and deploy [Wazuh VM](../deploy/wazuh/README.md); the provisional allocation is not authorization to starve the host/firewall.
3. Enroll the desktop, test an endpoint event, ingest pfSense syslog, then verify the separate Suricata EVE transport.
4. Run `connect wazuh`, combined snapshot and report; missing systems remain UNKNOWN.
5. Connect a local MCP client to the read-only stdio server. An AI planner can use these tools, but no autonomous change broker or fully autonomous remediation loop is implemented.
6. Add indexed-alert access, token renewal, local unattended secret handling and Windows ACL-safe polling in subsequent changes. Move long-lived collection to an always-on host when ready.

## Suricata placement decision

Keep the existing package in the firewall VM initially. Creating another VM without packet mirroring does not create visibility. A later dedicated sensor requires a verified switch SPAN/TAP or virtual-switch mirror, a dedicated capture interface and tested coverage. Merely sharing a Proxmox bridge does not ensure receipt of other guests' unicast traffic. Do not insert an untested inline bridge into the working home internet path. Netgate notes inline/netmap support depends on compatible hardware; do not assume VirtIO inline behavior works because routing works.

[Netgate IDS/IPS](https://docs.netgate.com/pfsense/en/latest/packages/snort/index.html), [hardware sizing](https://docs.netgate.com/pfsense/en/latest/hardware/size.html).
