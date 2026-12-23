# Build and test WATCHKEEP locally

## Fixture-only smoke tests (no infrastructure)

Run this on the repository (default branch after the initial-build merge):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
python scripts/local_smoke.py
watchkeep snapshot
watchkeep report
watchkeep doctor
```

Expected: all tests that use the standard library pass, snapshot outputs `mode=fixture` and `simulation=true`, triage reports `not_assessed`. If MCP SDK tests are skipped, this is expected until the optional package is installed:

```bash
python -m pip install -e '.[mcp]'
python -m unittest discover -s tests -v
```

MCP Python SDK v2 is documented at https://py.sdk.modelcontextprotocol.io/. The stdio MCP server advertises only read-only observation and triage tools and never exposes admin operations. Validate the exact stdio surface an MCP client will launch:

```bash
python scripts/mcp_stdio_check.py
```

Expected: `PASS: stdio server 'watchkeep-observer'` with 11 read-only tools and a fixture snapshot; it skips cleanly if the SDK is absent.

For the bounded watcher:

```bash
mkdir -p "$HOME/.local/share/watchkeep"
chmod 700 "$HOME/.local/share/watchkeep"
watchkeep watch --iterations 1 --output "$HOME/.local/share/watchkeep/snapshots.jsonl"
```

The snapshot file is local and private, rotates after 16 MiB and includes *fixture evidence* by default. Full simulation is not equivalent to live integration or recovery testing.

## CI blocker

On Nov 22 and during subsequent development, GitHub Actions jobs have failed at allocation (runner_id=0, no steps). This is tracked in Issue #7. Tests have not run remotely; do not accept, merge, or tag the release until CI actually executes and is green. Look in Settings → Actions and account/org usage/billing as described by [CI_TROUBLESHOOTING.md](CI_TROUBLESHOOTING.md).

## Agent test strategy

- Unit: each Proxmox/Wazuh/NAS/pfSense source has bounded and redacted fields.
- Negative: disallowed tool names, malicious VM names, invalid TLS URL, missing auth, expired Wazuh JWT and oversized data fail UNKNOWN.
- Integration (G3): use strictly read-only PVE token, no root SSH or admin browser credentials, and preverified CA trust.
- Fault injection (G4): simulate a missing firewall VM, storage pressure, failed backup report and Wazuh disconnection without stopping household services.
- Architecture: JÄGER SDK not yet integrated; the WATCHKEEP harness manifest is non-executable design intent.

No claim of compliance, customer readiness or autonomous remediation follows from these tests.
