# Windows desktop bootstrap

Temporary deployment host: the operator's main Windows desktop. The same adapters can move to the Mac mini later. Live LAN access is performed here, not from a cloud agent workspace.

## Install and test without credentials

Install Git and Python 3.11+ first. In PowerShell, from your chosen project directory:

```powershell
git clone --branch feat/initial-buildkit https://github.com/0xhackerfren/Project-WATCHKEEP.git
cd Project-WATCHKEEP
.\deploy\windows\Setup-Watchkeep.ps1
```

Existing checkout: switch to `feat/initial-buildkit` and pull before running setup. If local script execution is blocked, use `Set-ExecutionPolicy -Scope Process RemoteSigned` in this terminal only, subject to your device policy. Administrator privileges are not required for WATCHKEEP. Do not bypass organization-managed policy.

## Connect one source at a time

Use your actual LAN address or certificate hostname and an independently verified CA PEM. The hostname/IP must match the certificate's SAN. Export the **public CA certificate**, never its private key. For Proxmox, the default cluster CA is available as `/etc/pve/pve-root-ca.pem` on the node; copy via your trusted administrative channel. For pfSense use the CA that issued the webConfigurator certificate, or replace an unsuitable certificate with one that has the correct SAN. A browser's certificate exception does not configure Python trust.

```powershell
.\deploy\windows\Start-Watchkeep.ps1 -Action Test -Source pfsense -Endpoint 'https://firewall.example.invalid' -CaFile 'C:\secure\pfsense-ca.pem'
.\deploy\windows\Start-Watchkeep.ps1 -Action Test -Source proxmox -Endpoint 'https://pve.example.invalid:8006' -CaFile 'C:\secure\pve-ca.pem'
.\deploy\windows\Start-Watchkeep.ps1 -Action Test -Source wazuh -Endpoint 'https://wazuh.example.invalid:55000' -CaFile 'C:\secure\wazuh-ca.pem'
```

The launcher prompts for the relevant saved credential with hidden input. pfSense uses the raw API key. Proxmox uses `watchkeep@pve!observer=TOKEN_SECRET` (no `PVEAPIToken=` prefix). Wazuh uses a JWT issued to a read-only manager API identity. Credentials are passed in the child process environment, never CLI arguments or source files; the launcher's environment changes are restored afterward. The credential is necessarily plaintext in process memory while used. This is an interactive bootstrap, not an unattended secret store.

`connect` returns exit 0 only when all checks for that source succeed; configuration, TLS, authentication and reachability failures return exit 1 with sanitized guidance. Empty inventories still require permission verification.

## Combined observation

Set nonsecret source endpoints and CA paths in the current terminal. The launcher will prompt for each configured source's credential. `.env.example` documents names; no `.env` loader is provided.

```powershell
$env:WATCHKEEP_PFSENSE_ENDPOINT = 'https://firewall.example.invalid'
$env:WATCHKEEP_PFSENSE_CA_FILE = 'C:\secure\pfsense-ca.pem'
$env:WATCHKEEP_PROXMOX_ENDPOINT = 'https://pve.example.invalid:8006'
$env:WATCHKEEP_PROXMOX_CA_FILE = 'C:\secure\pve-ca.pem'
# Add Wazuh endpoint and CA variables once its VM is ready.
.\deploy\windows\Start-Watchkeep.ps1 -Action Snapshot
.\deploy\windows\Start-Watchkeep.ps1 -Action Report
```

Missing sources remain UNKNOWN. These commands print observations to the terminal; protect any saved output. Native Windows continuous JSONL polling is supported when the JSONL output path is inside your user profile (for example `C:\Users\<you>\watchkeep\observations.jsonl`); the watcher refuses files outside the profile, symlinked or multi-linked paths because profile ACLs are the Windows privacy enforcement. Keep the Mac service as the independent supervised collector for continuous duty. Sleeping or shutting down the desktop stops collection.

## Agent/MCP use

Run setup with `-WithMcp` to install the official MCP SDK v2. For initial interactive validation, `Start-Watchkeep.ps1 -Action Mcp` prompts for configured credentials and starts a stdio MCP server. The server waits for a client; it is not an interactive shell. An actual MCP client integration must inject credentials from a protected local secret store and invoke `.venv\Scripts\python.exe -m watchkeep.mcp_server` with `WATCHKEEP_MODE=live`. Do not place raw keys in a committed MCP configuration. The model receives only bounded observations and no mutation tools.

Validate the read-only tool surface offline before pointing an editor at it: `python scripts/mcp_stdio_check.py` (fixture mode, no credentials). A machine-local client configuration belongs in an ignored file such as `.cursor/mcp.json`; see `.cursor/mcp.json.example`.

## Before live use

- Proxmox: complete the dedicated user/token audit ACL setup in [RBAC](../../docs/RBAC.md). Both user and privilege-separated token need permissions.
- pfSense: retain global read-only mode. A key inherits its creator's privileges; a key created while logged in as admin is not a dedicated low-privilege identity. Create a dedicated API user and generate its key under that user for the final deployment.
- The pfREST allowed-interface option restricts the destination interface IP used for the request. Match the API URL to an allowed local interface address. Restrict the desktop's source IP separately in firewall rules and the API access list.
- Permit only the intended desktop/management source to control-plane ports; no WAN publishing.
- Self-signed management endpoints with no internal CA yet: capture the presented certificate with `python scripts/capture_tls_cert.py --host <host> --port <port> --out secrets/<service>-ca.pem`, verify the printed SHA-256 fingerprint against the browser certificate view, then set the service's `WATCHKEEP_*_CA_FILE` to that path. Adapters always verify TLS; never disable verification.

References: [pfREST authentication](https://github.com/pfrest/pfSense-pkg-RESTAPI/blob/master/docs/AUTHENTICATION_AND_AUTHORIZATION.md), [pfREST access restrictions](https://github.com/pfrest/pfSense-pkg-RESTAPI/blob/master/docs/SECURING_API_ACCESS.md).
