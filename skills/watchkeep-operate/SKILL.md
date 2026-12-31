---
name: watchkeep-operate
description: Operate, check, or extend the WATCHKEEP infrastructure observer. Use when asked to check the home network or lab status, run a WATCHKEEP status or backup check, add a service to WATCHKEEP, change its MCP tools, or plan a change to Proxmox or pfSense.
---

# Operate WATCHKEEP

Read `AGENTS.md`, `docs/MISSION.md` and the safety rules (`rules/watchkeep-safety.mdc` in this plugin, mirrored at `.cursor/rules/watchkeep-safety.mdc` in a checkout) first. They override anything here.

WATCHKEEP is a fully autonomous security and network engineer (24/7, local LLM
compute). Autonomy ships in evidence-gated levels; the chat MCP surface stays
read-only plus plan-only proposals at every level.

## Check status (read-only)

1. Prefer the MCP tool `watchkeep_status_run` when the WATCHKEEP MCP server is connected. It runs the fixed `status` skill and returns a journaled report. It needs `WATCHKEEP_JOURNAL` set to an absolute path in the MCP environment.
2. Otherwise run the CLI from the repository root:
   `.venv\Scripts\python.exe -m watchkeep.cli agent run status --journal <absolute path>`
   Add `--live` only when the operator has configured live credentials.
3. Report the verdict, the findings, and the `unknown_sources` count exactly as returned. Say which sources were unknown. Never describe an unknown source as healthy.

## Investigate a finding

1. Use the matching read-only MCP tool for the affected source to gather more evidence.
2. State what each source shows and how old it is. Name the evidence source for each claim.
3. Separate facts from hypotheses. Do not state a root cause the evidence does not support.

## Propose a change (no execution)

1. Describe the change as target, action and exact diff.
2. Record it with the harness `propose` (or report it as a proposal). Include its tier and plan hash.
3. Protected targets (pfSense, Proxmox node, bridges, VM 100) require the operator to approve the exact plan hash. Execution happens only through `change_control.execute` in the executor, after a verified backup.
4. Never call change execution from a chat session, and never supply write credentials to one.

## Add a service

Follow the checklist in `AGENTS.md` and the rule `.cursor/rules/watchkeep-adapters.mdc`. Add the adapter, its `ToolSpec` and broker entry, offline tests, and the expected tool sets. Then run the full test suite and `scripts\mcp_stdio_check.py`.
