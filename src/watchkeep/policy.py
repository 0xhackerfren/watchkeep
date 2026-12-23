"""Autonomy policy: who must approve what, per the ladder in docs/MISSION.md.

Levels (WATCHKEEP_AUTONOMY, read from the process environment):

- ``supervised``: every change needs an operator-typed plan hash (default).
- ``trusted``: service-tier changes apply without per-flight approval; the
  protected class (pfSense, Proxmox nodes, bridges, VM 100) still needs the
  operator's hash at every level.

Unknown or empty levels fail closed to ``supervised``. Journals, post-change
verification and automatic rollback apply at every level: they are the agent's
own state tracking and recovery path, not operator ceremony.
"""
from __future__ import annotations

import os

from .change_control import Tier, tier_for

LEVELS = ("supervised", "trusted")
DEFAULT_LEVEL = "supervised"
LEVEL_ENV_VAR = "WATCHKEEP_AUTONOMY"


def autonomy_level(environ=None) -> str:
    env = os.environ if environ is None else environ
    level = (env.get(LEVEL_ENV_VAR) or "").strip().lower()
    if level in LEVELS:
        return level
    return DEFAULT_LEVEL


def approval_required(target: str, level: str | None = None) -> bool:
    """True when this target needs an operator-typed approval at this level."""
    resolved = autonomy_level() if level is None else level
    if tier_for(target) is Tier.PROTECTED:
        return True
    if resolved == "trusted":
        return False
    return True