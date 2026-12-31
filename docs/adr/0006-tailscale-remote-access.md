# ADR 0006: Tailscale remote access monitoring

**Status:** Accepted by operator, December 23, 2026.

## Context

Remote access to the home network runs through a dedicated Tailscale subnet
router guest (unprivileged LXC, VMID 130 in the reference fleet manifest,
`/dev/net/tun` passthrough, see `infra/terraform/tailscale_ct.tf`). Until now
WATCHKEEP could observe that the container exists and runs, but not whether
the tailnet enrollment, subnet routes, or device keys are healthy. A subnet
router is a trust bridge between the tailnet and the LAN, so its state must
be observable evidence, not assumption. UNKNOWN is never healthy.

## Decision

1. **Control-plane API is the observation source.** A read-only adapter
   (`src/watchkeep/tailscale_readonly.py`) reads one fixed endpoint,
   `GET /api/v2/tailnet/-/devices?fields=all`, from the configured HTTPS
   origin (default `https://api.tailscale.com`; a self-hosted control plane
   sets `WATCHKEEP_TAILSCALE_ENDPOINT`). The `-` tailnet segment resolves to
   the token's own tailnet, so no tailnet name, device name, or address is
   ever baked into shared logic or fixtures.
2. **Counts and booleans only.** The adapter projects device counts
   (connected, authorized, ephemeral, expired keys) and per-router route
   counts with a fully-enabled flag. It drops device names, hostnames, owner
   emails, tailnet addresses, MagicDNS names, node and machine keys, and the
   advertised/enabled CIDRs themselves. CIDRs are LAN data; counts plus the
   enabled flag carry the health signal without leaking the routed subnets.
3. **Credential is scoped and secret.** `WATCHKEEP_TAILSCALE_API_TOKEN`
   lives only in gitignored `secrets/*.env`. Preferred form is an OAuth
   client token with the `devices:core:read` scope; a user API key is the
   fallback and inherits the owning user's permissions, so it should be
   rotated and revoked like any other credential. The guest's own auth key
   (`tskey-auth-...`) is a separate operator secret used once inside the
   guest at enrollment; it never enters WATCHKEEP configuration.
4. **Subnet router posture stays narrow.** The guest advertises only the
   operator-approved CIDRs (never a supernet), does not advertise an exit
   node, and access is constrained by tailnet grants/ACLs to named sources.
   Route approval happens in the admin console or the API enable step, both
   operator actions. WATCHKEEP observes; it does not enroll, advertise, or
   approve routes. Enabling routes is a mutation outside the read-only
   surface and stays with the operator.
5. **Guest work runs through the harness console.** LXC guests have no VNC
   console; they use the termproxy terminal. The MCP console surface
   therefore exposes term tools (`console_term_type`, `console_term_read`)
   alongside the VNC tools for VMs, under the same operator switch
   (`WATCHKEEP_CONSOLE=1`), protected-VMID guard, and journaling (typed
   text hashed, never stored). Guest setup and status checks go through
   these tools or the identical `run_term_actions` harness function, never
   ad-hoc SSH. The host shim carries the same fixed-recipe lane for LXC
   guests as `ct.guest-exec` (`pct exec` with shim-fixed scripts, routes
   validated, auth key read only from a guest-side operator file), mirroring
   the existing `vm.guest-exec` precedent.
6. **Denylist covers Tailscale shapes.** `scripts/sync_public.py` flags
   `tskey-api-`/`tskey-auth-` key shapes and real `*.ts.net`
   tailnet hostnames so neither can reach the public tree. Reports carry
   pattern name and count only, never matched text.

7. **Pentesting segment lives in pfSense.** The advertised route is a
   dedicated pentesting VLAN segment built on the firewall through the
   pfSense shim ops `vlan.add`/`interface.add` (WATCHKEEP-managed
   descriptions only, backup-first, anti-lockout invariant), with the
   second CT NIC added through the host shim (ADR 0005 parity). One-time
   provisioning on a fresh host is `deploy/pve/watchkeep_setup.sh`, which
   wraps the existing identity, shim, and agent-access installers and
   finishes with the Tailscale CT phase. After that single run the agent
   needs no further host shell; remaining operator acts are secret entry
   and tailnet route approval only.

## Consequences

- `watchkeep agent run remote_access` (and the MCP tools
  `tailscale_device_summary`, `tailscale_subnet_router_summary`) report
  UNKNOWN until the token is provisioned. That is correct behavior, not a
  defect to paper over with fixture data.
- The adapter fails closed on malformed bodies, oversized responses, and
  non-boolean state fields; the broker reports UNKNOWN.
- Guest bring-up and verification steps live in `docs/TAILSCALE.md`;
  `deploy/guests/tailscale_ct_setup.sh` is the reusable in-guest installer.
