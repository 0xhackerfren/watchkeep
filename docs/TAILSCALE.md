# Tailscale subnet router: setup and WATCHKEEP monitoring

Remote access runs on a dedicated unprivileged LXC (VMID 130 in the
reference fleet manifest) with `/dev/net/tun` passthrough. WATCHKEEP
observes the tailnet through the control-plane API; it never enrolls
devices or approves routes. Design record: ADR 0006.

All addresses below are examples. Real routes, keys, and tailnet names are
operator secrets and never enter git.

## 1. Container prerequisites (Proxmox host)

Official pattern: https://tailscale.com/docs/features/containers/lxc/lxc-unprivileged

```bash
pct set 130 --dev0 /dev/net/tun
pct set 130 --features nesting=1,keyctl=1
pct shutdown 130; pct start 130   # older PVE: full restart applies the device
pct exec 130 -- ls -l /dev/net/tun
```

The Terraform definition in `infra/terraform/tailscale_ct.tf` already
declares the device passthrough for a fresh deploy. Verify it survived on
an existing container with `pct config 130 | grep -E 'dev0|features'`.

## 2. In-guest setup (inside the CT)

Through WATCHKEEP (preferred): with `WATCHKEEP_CONSOLE=1` in the MCP
environment, the term console tools `console_term_type` and
`console_term_read` drive the LXC terminal (termproxy) under the same
guard and journaling as the VNC console tools. LXC guests have no VNC
console, so the VNC tools cannot be used for CT 130. The same path is
available from the harness as `pve_console.run_term_actions`. Protected
VMIDs (pfSense, VM 100) stay refused unless the operator names them in
`WATCHKEEP_CONSOLE_SETUP_VMIDS` for a setup window.

Host-side lane: the Proxmox host shim exposes `ct.guest-exec` with two
fixed recipes, `tailscale-status` (read-only, filtered output) and
`tailscale-setup` (installs, enables forwarding, advertises the validated
routes). Recipe text is fixed in the shim source; the only parameter is
the route list. The guest auth key is never a shim parameter: the setup
recipe reads `/root/.watchkeep-tailscale-authkey` inside the guest when
present (operator-written, mode 600), and refuses to enroll without it
when the guest is not already enrolled. Shim invocations are journaled
by input hash only.

`deploy/guests/tailscale_ct_setup.sh` installs Tailscale from the official
apt repository, enables IP forwarding, applies the UDP GRO tuning, and runs
`tailscale up`. It takes three operator-supplied values as environment:

```bash
# example only: advertise the management LAN segment your peers must reach
WATCHKEEP_TAILSCALE_ROUTES=192.168.10.0/24 \
WATCHKEEP_TAILSCALE_AUTHKEY=<from-secret-store> \
WATCHKEEP_TAILSCALE_HOSTNAME=tailscale \
  bash tailscale_ct_setup.sh
```

Rules:

- Advertise the narrowest CIDR that covers the approved segment. Never
  `0.0.0.0/0`: no exit node by default.
- The reference route is a dedicated pentesting segment. Build it in
  pfSense through the pfSense shim (protected class: the setup paste is
  the approval, exactly like `bootstrap_watchkeep.sh`):

  ```json
  {"op": "vlan.add", "params": {"parent": "vtnet0", "tag": "60", "descr": "WATCHKEEP: pentest"}}
  {"op": "interface.add", "params": {"vlanif": "vtnet0.60", "descr": "WATCHKEEP: pentest", "ipaddr": "192.168.60.1", "subnet": "24"}}
  ```

  Parent device names, tags, and addresses above are examples. The shim
  refuses duplicates, non-`WATCHKEEP:` descriptions, and any change when
  the admin-SSH rule is missing; every change is preceded by a config
  backup. Then give CT 130 a second NIC on the segment through the host
  shim (`ct.set` with a `net1` entry: bridge, tag, static IP), and run
  the `tailscale-setup` recipe advertising that segment's CIDR.
- Use a tagged auth key (for example `tag:infra`) bound to the subnet
  router, with key expiry disabled only if the operator accepts that
  trade-off explicitly. Prefer short-lived keys plus re-enrollment.
- After `tailscale up`, approve the advertised routes in the admin console
  (Machines, select the device, Subnet routes, approve). Advertised is not
  enabled until this step happens.
- Clients that should use the route run `tailscale set --accept-routes`
  (Linux) or enable it in the client UI. Constrain reachability with
  tailnet grants/ACLs to named source users, groups, or tags; do not grant
  the whole tailnet the LAN.

## 3. WATCHKEEP monitoring configuration

Add to gitignored `secrets/observer.env` (see `.env.example`):

```ini
WATCHKEEP_TAILSCALE_API_TOKEN=<load-from-secret-store>
# Only for a self-hosted control plane:
# WATCHKEEP_TAILSCALE_ENDPOINT=https://control.example.invalid
```

Preferred credential: OAuth client access token with scope
`devices:core:read`. Fallback: a user API key from the admin console Keys
page; it carries the owner's permissions, so treat it as a master-tailnet
credential, store it only in `secrets/`, and rotate on suspicion.

API reference: https://tailscale.com/api
(`GET /api/v2/tailnet/-/devices?fields=all`, scope `devices:core:read`).

The adapter requests the token's own tailnet (`-`), projects counts and
booleans only, and drops names, addresses, keys, and route CIDRs.

## 4. Verify

```powershell
.venv\Scripts\python.exe scripts\run_with_secrets.py --secrets D:\absolute\path\secrets\observer.env -- doctor --live
.venv\Scripts\python.exe scripts\run_with_secrets.py --secrets D:\absolute\path\secrets\observer.env -- agent run remote_access --journal D:\absolute\path\remote-access.jsonl --live
```

Expected evidence:

- `tailscale_device_summary`: device totals with connected and authorized
  counts; an expired-key count above zero is a finding, not a footnote.
- `tailscale_subnet_router_summary`: one row per router with advertised
  and enabled route counts. `routes_fully_enabled=false` means advertised
  but not approved (or partially approved) in the console.
- MCP tools `tailscale_device_summary` and
  `tailscale_subnet_router_summary` when the WATCHKEEP MCP server runs in
  live mode.

Inside the guest, `tailscale status` should show BackendState `Running`
with no health warnings, and `tailscale ip` shows the tailnet address.
Never paste guest output containing addresses or names into git.

## 5. Revocation test and rollback

- Revoke test: disable one test device or remove a test grant, confirm the
  device loses LAN reachability, then restore. Record date and outcome in
  the private journal, not in git.
- Rollback: remove the enabled routes in the admin console first, then run
  `tailscale down` in the guest and disable the service. The container can
  then be stopped; the tailnet returns to no path to the LAN.
- Suspected key compromise: revoke the API token and the guest auth key in
  the console immediately; WATCHKEEP then reports UNKNOWN for Tailscale,
  which is the safe failure state.
