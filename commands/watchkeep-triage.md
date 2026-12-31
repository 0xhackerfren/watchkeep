---
name: watchkeep-triage
description: Produce deterministic evidence-linked triage findings from a Watchkeep snapshot. Never remediates.
---

# Watchkeep triage

Arguments: $ARGUMENTS (optional scope note, for example a guest VMID to focus evidence gathering on).

1. Prefer the MCP tool `watchkeep_triage` (snapshot plus deterministic triage in one call).
2. For a named finding, gather corroborating read-only evidence with the matching MCP observation tools first, and cite the source of each claim.
3. Separate facts from hypotheses. Never state a root cause the evidence does not support, and never call a remedy tool: triage proposes, the executor acts only on approved plans.
