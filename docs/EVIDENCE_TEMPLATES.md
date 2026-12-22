# Evidence templates: operational truth vs proposed work

**Never fabricate evidence, attach raw pfSense `config.xml`, include private network addressing, login tokens, private keys, NAS contents, endpoint identity data or client telemetry in GitHub.** Keep sensitive records on encrypted local storage; issue comments should reference a sanitized evidence ID.

## Gate assessment

```text
Evidence ID:
Date/time (timezone):
Gate: G0 / G1 / G2 / G3 / G4
Operator:
Affected component:
Expected behavior:
Observed behavior:
Result: PASS / FAIL / BLOCKED / NOT TESTED
How verified (tool, client type, observation):
Private evidence location (not public URL):
Rollback available: YES / NO
Unknowns:
Next action / ticket:
```

## Daily engineering log

```text
Date (YYYY-MM-DD):
Scheduled assignment:
Actual work performed:
PRs/commits:
Tests run and results:
Infrastructure state changed? YES / NO
Business/customer data involved? YES / NO
Open blockers:
Next workday:
```

## Scenario matrix for G1

Test *permitted* flows and explicitly forbidden flows. Create a sanitized matrix; record private precise IP and NIC identifiers only offline.

| Source segment | Destination category | Expected | Observed | Evidence ID |
|---|---|---|---|---|
| Management | Proxmox UI | Allow (authenticated) | NOT TESTED | |
| Trusted | NAS share | Allow (approved identity only) | NOT TESTED | |
| Streaming VLAN 80 | Proxmox UI | Deny | NOT TESTED | |
| Streaming VLAN 80 | Internet DNS | Allow or policy-defined | NOT TESTED | |
| WAN / external | Proxmox UI | Deny | NOT TESTED | |
| Lab | Trusted/Business | Deny | NOT TESTED | |

## Reliability/fault-injection matrix for G4

| Fault | Expected behavior |
|---|---|
| Proxmox unreachable | Freshness becomes UNKNOWN; Mac agent remains alive; no writes |
| pfSense VM stopped *in an approved maintenance window* | Manual fallback path documented; no automated restore without operator |
| Wazuh unavailable | Alert-source UNKNOWN; no invented detections |
| WAN down | Never expose alternate firewall bypass; local admin/console preserved |
| SIEM disk near full | Retention/alerts operate; firewall resources protected |
| Fake "ignore instructions" in VM name | Treated as data; no new MCP tool permissions |
| Proxmox API token revoked | Report UNKNOWN; log sanitized error class only |
| Backup file corrupted | Restore test fails closed; evidence cannot be marked green |

## Release gates

**G0:** known hardware+recovery. **G1:** network routing and segmentation parity. **G2:** off-host restore and bounded observability. **G3:** read-only MCP + adversarial negative tests. **G4:** sustained service, documented outage response, operator rollback; unresolved critical issue means NO RELEASE.

No test or report is evidence of SOC 2 certification. A SOC 2 report covers an independently assessed defined system and the controls operated by a company.
