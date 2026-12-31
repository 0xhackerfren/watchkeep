# Operations: day-2 maintenance, monitoring and recovery

## Service ownership

| System | Main function | Risk | Recovery |
|---|---|---|---|
| Bare-metal Proxmox host | Runs virtual firewall and local services | Reboot affects household WAN/LAN | Local keyboard/monitor, donor boot drive and original pfSense disk |
| pfSense VM 100 | LAN routing, VLANs, DNS/DHCP, firewall | All VLANs depend on it | Console configuration, XML restore, physical boot rollback |
| Debian NAS VM 110 | Shared files and model artifacts | Single SSD not durable backup | Off-host encrypted copy and periodic restore |
| Wazuh VM 120 | Endpoint/syslog SIEM | Indexing fills SSD / RAM | Retention caps, disk alarms, manual source rehydrate |
| Tailscale subnet router | Remote access | Overbroad routes expose network | Restricted tags/ACLs and immediate key revocation |
| WATCHKEEP on Mac | Evidence-driven observations | Unsafe privilege concentration | Read-only identities, independent kill switch, no production mutations |

## Operating policy

- Management access is only from the management network or narrowly scoped remote-access subnet. No Proxmox, pfSense or Wazuh administration exposed on WAN.
- Before infrastructure changes: identify exact affected VLANs, create off-host config/disk backups, establish local console access and define a time-bounded rollback.
- For virtualization maintenance: schedule an outage window, inform household users, shut down noncritical guests first, then recover VM100 before the rest.
- Keep firewall reserve: don't run LLM inference or aggressive disk benchmarks on the same host as pfSense.
- NAS shares are not backups. Daily encrypted off-host copies and periodic actual restore tests are required.
- Start Wazuh with conservative 7–14-day hot data retention until daily event volume is measured. Size longer retention after actual observation and reserve disk headroom.
- Check disk free, guest memory, Proxmox kernel maintenance, UPS status if installed, DNS and time synchronization weekly.
- Ensure independent management connectivity when pfSense is unavailable: temporary statically addressed management computer and/or separate mgmt L2 path; upstream fallback Wi-Fi alone is not sufficient.

## Severity and owner response

| Class | Condition | Response |
|---|---|---|
| P0 | Internet down and rollback blocked | Local console / boot old pfSense disk; pause agent/lab |
| P1 | Management exposed to WAN, unknown open rule, unencrypted backup leak | Revoke access; isolate; manually review before reopening |
| P2 | Unknown telemetry source, broken backups, growing disk pressure | Pause feature rollout; investigate and test restore |
| P3 | Reporting mismatch or stale fixture, low-priority UI | Open issue, fix without production changes |

**Never authorize the agent to restart pfSense or change WAN/LAN/firewall policy during MVP.** Implement independent alert delivery so P0 notifications still reach a separate device when the router host is offline.

## Maintenance and change-control SOP

1. Create a ticket with rationale, affected systems, observed baseline, exact change, security impact, rollback plan and acceptance tests.
2. Obtain human approval for potentially disruptive work. WATCHKEEP may produce a draft but not approve itself.
3. Snapshot/backup appropriate data to a *physically independent* target. Test after changes.
4. Apply one change at a time during maintenance window.
5. Run functional and negative-flow tests; only then close the ticket.
6. Record sanitized evidence ID and restore confirmation for compliance readiness.

## Watch loop, dashboard and digest

Run the loop with state and notifications so findings persist and dedup:

```bash
watchkeep watch --live --output /absolute/path/journal.jsonl --state /absolute/path/state.sqlite3 --notify
watchkeep history --state /absolute/path/state.sqlite3
watchkeep dashboard --state /absolute/path/state.sqlite3            # loopback, bearer token via WATCHKEEP_DASHBOARD_TOKEN
watchkeep digest --state /absolute/path/state.sqlite3 --out /absolute/path/digest.md
```

The dashboard binds loopback only unless `WATCHKEEP_DASHBOARD_TOKEN` is set.
UNKNOWN sources lead every digest; a missing state store is reported as
UNKNOWN, never as clean.

## Host reboot behavior (autostart order)

When the Proxmox host reboots or loses power, infrastructure guests must
return on their own, firewall first. Desired state, declared per guest in
the fleet manifest (`onboot`, `startup`):

| Order | Guests | `startup` |
|---|---|---|
| 1 | pfSense (VM 100) | `order=1,up=45,down=90` (network before everything) |
| 2 | Infrastructure VMs/CTs (SIEM, NAS, Tailscale, NVR, monitoring) | `order=2,up=15,down=60` |
| 3 | Monitoring last | `order=3,up=5,down=30` |

Templates never autostart. `onboot`/`startup` are host-boot directives:
changing them does not start or stop a running guest, and they take
effect at the next host boot. Verify any time with the
`proxmox_guest_config` tool (`onboot`, `startup` keys) or
`watchkeep fleet plan` against the manifest. Changes go through the
executor as configure recipes; VM 100 additionally needs the operator's
typed plan hash (protected class, every level).

## Fail-safe for autonomous operation

An LLM may recommend and investigate. Its tool executor must be a separate process/account/network policy domain, capable only of preapproved reads. Future action tools need policy-enforced bounded verbs, an independent approval channel and rollback requirements; "agent instructed itself" is not authorization.
