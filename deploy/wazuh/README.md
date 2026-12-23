# Dedicated Wazuh VM and acceptance runbook

Status: prepared deployment files; no live installation or ingestion verified. Use [full stack sequence](../../docs/STACK_SETUP.md) with this runbook.

## VM specification (provisional until host capacity is confirmed)

Ubuntu Server 24.04 LTS, 4 vCPU, 8 GiB fixed RAM (no ballooning below this), 80 GiB thin disk with free-pool monitoring, one VirtIO NIC on the existing Servers network. Suggested VM ID 110 **only if unused**. Enable boot at host startup after pfSense. Do not attach a WAN NIC, change a host bridge, or reuse the pfSense VM/disk. Keep host and pfSense RAM reserved before committing these resources. A 50 GB minimum does not guarantee a particular retention duration at your event rate.

Install Ubuntu from the official ISO in Proxmox's **Create VM** wizard. Select your existing storage/Servers bridge and actual VLAN tag; do not guess bridge names or tags from examples. Set a DHCP reservation or approved static address outside the dynamic pool, DNS and NTP. Confirm the VM reaches package repositories and the desktop reaches its intended management address.

## Install in the new VM

Copy `bootstrap.sh` to the VM. Open a root shell **inside that VM**, then run:

```bash
bash bootstrap.sh --plan
bash bootstrap.sh --download
# Review /root/watchkeep-wazuh-install/wazuh-install.sh and record its checksum privately.
bash bootstrap.sh --install
systemctl is-active wazuh-manager wazuh-indexer wazuh-dashboard filebeat
```

The script uses the official Wazuh 4.14 installation assistant with `-a`. It does not pin the downloaded script's hash; the printed hash is a local review record, not independent authenticity verification. The assistant prints credentials: keep the terminal/private archive secure. Do not upload installer logs, password files or `wazuh-install-files.tar` to GitHub. Use Wazuh's coordinated upgrade procedure, not independent component upgrades.

## Required network paths

| Source | Destination | Port | Purpose |
|---|---|---|---|
| Admin desktop | Proxmox management | TCP 8006 | GUI and scoped PVE API |
| Admin desktop | pfSense allowed interface address | TCP 443 or actual GUI port | GUI and scoped pfREST |
| Admin desktop | Wazuh VM | TCP 443 | Dashboard |
| WATCHKEEP desktop | Wazuh VM | TCP 55000 | Read-only manager API |
| Enrolled Windows/Mac/Linux endpoints | Wazuh VM | TCP 1514 | Agent events |
| Approved enrolling endpoints | Wazuh VM | TCP 1515 | Enrollment; constrain after rollout |
| pfSense selected source address | Wazuh VM | UDP 514 | Firewall/system syslog only |
| Wazuh components on same VM | Local indexer | TCP 9200 | Indexing and alert queries; no general LAN access |

These are intended allow rules, not a script to overwrite your existing firewall. Restrict the guest firewall as well as routed VLAN ACLs. Restrict SSH to the management desktop if used. No WAN port forwards. Desktop and management API reads are not substitutes for agent log transport.

## Ingestion sequence

1. Enroll the Windows desktop using **Deploy new agent** in the Wazuh dashboard and its version-matched generated command. Verify the agent is active and that a benign Windows event reaches the dashboard. Add Mac and Linux agents afterward. An active agent alone does not prove alert indexing.
2. Back up `/var/ossec/etc/ossec.conf`, merge the substituted `pfsense-syslog.xml.example` inside its existing `ossec_config`, and restart `wazuh-manager`. On pfSense use **Status → System Logs → Settings → Remote Logging Options**, target the Wazuh VM's UDP 514 listener and select firewall/system logs initially. Check source IP matches the allowed-IP entry. Verify received filterlog lines with `wazuh-logtest`; raw receipt and alert creation are separate checks. Never enable blanket archival just to make a dashboard look populated.
3. Keep Suricata on the pfSense VM. Start with its existing working configuration; new interfaces should be tuned in alert-only mode before enabling blocking. Capture-interface visibility only covers traffic actually crossing those interfaces. Same-VLAN switching and encrypted payloads remain visibility limits.
4. Inspect your pfSense Suricata package's **EVE JSON** and **EVE syslog** options. Firewall remote logging does not automatically forward EVE JSON. Export selected alert events via a package-supported transport to a restricted collector, preserving a single JSON event per line. If this package build cannot send usable EVE directly, use a separate collector/relay; do not install a Linux Wazuh agent onto pfSense.
5. The collector must write validated JSON lines to `/var/log/watchkeep/suricata-eve.json` with restrictive ownership and bounded rotation before enabling `suricata-eve.xml.example`. Configure rotation (for example, daily/size-based with seven retained files) and confirm Wazuh reopens the file correctly. The provided localfile snippet only ingests a file; **the pfSense-to-collector transport is still a package-specific setup step**. Use `wazuh-logtest` to verify decoding and a controlled benign test to verify actual alert arrival and timestamps. Do not label this path operational based on the snippet alone.
6. Set an index retention policy for `wazuh-alerts-*` using the Wazuh index lifecycle UI; start at 14 days, review after measuring daily volume. Check that it is attached to existing indices and the index template for future indices. Retention is a time limit, not a byte cap. Monitor VM disk and host pool, warning at 70% and action at 85%; do not permit logs to exhaust the pfSense datastore.
7. Create a dedicated manager API user limited to agent reads. Obtain its short-lived JWT securely, trust the manager API's actual certificate CA, and run `watchkeep connect wazuh` from the desktop. Expiry currently requires token renewal by the operator.

## Acceptance evidence

- All four services active, dashboard reachable only from allowed sources.
- Agent enrollment and a benign endpoint event visible in indexed alerts with correct time.
- pfSense system/firewall logs received and decoder behavior verified; unmatched events reported honestly.
- Suricata test alert arrives through the EVE pipeline; no invented substitute events used as live evidence.
- API read succeeds with a scoped identity; revocation produces UNKNOWN; test no mutation against pfSense VM.
- Retention is attached, disk alarms work, VM backup is off-host and a restore has been tested.
- Desktop shutdown ends WATCHKEEP observation but does not stop Wazuh collection; host shutdown stops both Wazuh and the firewall, so use an independent outage monitor later.

WATCHKEEP currently reads manager **agent connectivity**, not indexed security alerts. The Wazuh dashboard provides alert investigation until a separately scoped indexer adapter is implemented. Automated response stays off during onboarding.

Sources checked November 24, 2026:
- [Wazuh quickstart and requirements](https://documentation.wazuh.com/current/quickstart.html)
- [Syslog listener](https://documentation.wazuh.com/current/user-manual/capabilities/log-data-collection/syslog.html)
- [Suricata JSON ingestion](https://documentation.wazuh.com/current/proof-of-concept-guide/integrate-network-ids-suricata.html)
