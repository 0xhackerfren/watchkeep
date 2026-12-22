"""Site-specific configuration resolved from the environment.

Shared logic never bakes in site values (AGENTS.md rule 6): the operator's
layout lives in configuration. Today that is the protected VMID set, the
reference deployment's firewall VM. Operators with a different layout set
WATCHKEEP_PROTECTED_VMIDS (comma-separated integers).

Invalid configuration fails closed: it must never silently disable
protection, so a bad value raises instead of falling back.
"""
from __future__ import annotations

import os

PROTECTED_VMIDS_ENV = "WATCHKEEP_PROTECTED_VMIDS"

# The reference home network protects VM 100, the pfSense firewall. The
# default exists so a bare clone keeps the documented safety property.
DEFAULT_PROTECTED_VMIDS = frozenset({100})


def protected_vmids(environ: dict[str, str] | None = None) -> frozenset[int]:
    """The protected VMID set for this deployment.

    Reads WATCHKEEP_PROTECTED_VMIDS when set ("100,150"); blank or unset
    returns the default. Malformed values raise: a deployment that cannot
    state its protected class must not start with protections weakened.
    """
    env = os.environ if environ is None else environ
    raw = (env.get(PROTECTED_VMIDS_ENV) or "").strip()
    if not raw:
        return DEFAULT_PROTECTED_VMIDS
    try:
        values = {int(part) for part in raw.split(",") if part.strip()}
    except ValueError:
        raise ValueError(
            f"{PROTECTED_VMIDS_ENV} must be comma-separated integers, got {raw!r}")
    if not values:
        raise ValueError(f"{PROTECTED_VMIDS_ENV} is set but resolves to no VMIDs")
    return frozenset(values)
