# Mac mini WATCHKEEP operator — safe starting deployment

WATCHKEEP should run independently from the Proxmox host so a hypervisor outage cannot silently kill its observer. The current release is an **early read-only prototype**. Do not treat its Python tool allowlist as independent production authorization or use a broad root/administrator token.

## Phase A: fixture 24/7 dry run (no infrastructure access)

```bash
git clone https://github.com/0xhackerfren/Project-WATCHKEEP.git
cd Project-WATCHKEEP
git switch feat/initial-buildkit
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python scripts/local_smoke.py
watchkeep doctor
watchkeep snapshot          # simulation=true
watchkeep report            # evidence-linked deterministic demo findings
mkdir -p "$HOME/.local/share/watchkeep"
chmod 700 "$HOME/.local/share/watchkeep"
watchkeep watch --iterations 1 --output "$HOME/.local/share/watchkeep/observations.jsonl"
```

The `watch` command defaults to fixture mode even if `WATCHKEEP_MODE=live` is in the environment. Its file is owner-only (0600), rotates once when over 16 MiB, and refuses symlink output paths. Note: this is a best-effort local log, **not** tamper-proof or cryptographically signed evidence.

## Optional launchd supervised fixture service

The checked-in `com.watchkeep.observer.plist.example` has **absolute-path placeholders**. Copy it into a local private LaunchAgent file, replace placeholders with paths to your verified virtualenv, data directory and logs, then use `launchctl` for your session. The template passes no credentials and does not enable live mode. Use macOS's native service manager to control startup/stop/restarts.

Do not check the resolved plist into Git if it contains machine-specific paths or future secrets. The service **must not** run as root. The agent is never permitted to use shell/SSH admin tools merely because it is always on.

## Phase B: explicitly authorized live read test (after network G1)

- [ ] Proxmox/pfSense VLAN parity and prohibited management flows independently validated
- [ ] PVE read-only API service identity configured and its write denial proven against a *disposable* VM
- [ ] PVE CA trust established and Mac connectivity restricted to management endpoint
- [ ] Passive pfSense log receiver path protected; file age and system clock sane
- [ ] Wazuh token scoped and ephemeral; expirations expected until rotation is implemented
- [ ] NAS share mounted under a restricted OS account; no admin credentials given to WATCHKEEP
- [ ] Backup status manifest populated with actual tested timestamps (if known), not guessed
- [ ] `watchkeep snapshot --live` produces observations and UNKNOWN for missing sources, no fixture fallback

**Do not convert the launchd template into a live service before credential isolation and revocation testing.** A real always-on autonomous agent requires stricter process/network isolation, robust token rotation, independent auditing, and external watchdogs.

## Development integration

The MCP stdio server exposes observation and triage tools to a local MCP client:

```bash
python -m pip install -e '.[mcp]'
WATCHKEEP_MODE=fixture watchkeep-mcp
```

It is not an HTTP service and the underlying agent reasoning/orchestration runtime is still part of JÄGER, **not implemented in WATCHKEEP**. The WATCHKEEP harness manifest is only a proposal pending verification against the real JÄGER SDK.

## Next safe sprint

Proxmox scoped token test → fixture daemon soak test → Wazuh lab deployment → passive syslog aggregation → local JSON snapshot / triage validation → integrate real JÄGER runtime with independent execution policy.
