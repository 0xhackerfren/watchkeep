# Business readiness, SOC 2-style controls and six-month product validation

**Principle:** A strong security-engineering demonstration, a private beta product, and a SOC 2 examination are different deliverables. Treat them separately and progress through evidence-backed gates.

## What the commercial product might be

**Proposed product:** A customer-side, self-hostable infrastructure operations observer that produces trustworthy incident and system-health narratives for small IT/security teams. An on-prem connector collects scoped telemetry from Proxmox, firewall and Wazuh. The central dashboard shows source evidence, operator review history and proposed remediations. **It does not have general administrative authority.**

**Early positioning (hypothesis):** Focus on operational visibility for Proxmox-centric IT teams/MSPs rather than trying to compete immediately with every cloud AI-SRE vendor. Validate actual buyer demand through interviews and pilots.

### Commercially meaningful customer outcomes

- Reduce human time spent collecting evidence when a VM, network service, backup or security sensor fails.
- Catch silent monitoring gaps and stale backups.
- Give an auditor/reviewer a source-linked record of infrastructure changes and incidents.
- Let a small team understand a network without giving a language model unrestricted credentials.

### Not a customer-facing production service in 2026

The December demo/home beta can live on the household Mac and Proxmox stack, but **do not** host real customers' logs, secrets or admin APIs on household infrastructure. Before real client trials, use a dedicated customer-controlled single-tenant connector, written pilot permission, clear data boundaries and a separate support/recovery channel. Cloud-hosted central management should initially receive redacted metadata only if the customer explicitly agrees.

## SOC 2 truth and readiness program

- SOC 2 is an independent CPA examination and report on a defined service organization's system and its controls. It is not a certification for a homelab, appliance or code repository.
- Type 1 examines control design at a point in time; Type 2 addresses operation over an examination period. The auditor determines scope and applicable criteria with management.
- A six-month private beta is **not automatically** a six-month SOC 2 Type 2 period. Controls, system description, personnel and evidence need to be in defined scope and operational throughout the chosen period.
- In late 2026 AICPA has proposed changes to SOC 2 criteria. Before entering an examination, confirm the then-applicable requirements with an independent CPA firm.
- ISO/IEC 27001 certification is a separate objective and framework; do not mix it with SOC 2 reporting terminology.

### Work backward from a future scoped examination

| Control family | Home infrastructure proof-of-concept | Commercial additional work | Evidence example |
|---|---|---|---|
| Organizational governance | Owner, risk register, written policies | Company-approved controls, owners, periodic reviews | Risk assessment and approval |
| Asset management | Inventories for VMs, NICs, accounts and datasets | Customer/site inventory, classification, asset disposal | Versioned inventory review |
| Identity and access | Named admin, MFA, least privilege, break-glass | SSO/IdP, employee lifecycle, recurring access review | Auth exports, reviewer signoffs |
| Change management | Git PR + ticket + rollback and tests | Production approvals, separation of duties, releases | Ticket + code diff + deployment record |
| Monitoring and incident response | Wazuh alert/triage/response runbooks | Support duty, notifications, incident SLAs and notifications | Alert, ticket, timeline, closure |
| Backup and BCP/DR | Physically independent backups, actual test restore | Documented recovery objectives and provider commitments | Restore job and integrity check |
| Secure development | Code scanning, branch protection, pinned deps | Release signing, vulnerability intake, third-party pen test | CI/SBOM/patch evidence |
| Data protection | Sensitive telemetry minimization, encryption | DPA/privacy policy, data lifecycle, subprocessor governance | Classification, retention, deletion ticket |
| Vendor management | Vendor/software register | Contracts, due diligence, risk reviews | Vendor review and renewal |

The agent may **collect and reconcile evidence**, but may never sign an access review, assert policy compliance, approve its own privileges or invent attestations. Evidence must be attributable to a source and a human reviewer.

## Private beta milestones: January–June 2027

| Month | Hypothesis | Deliverables | Exit measurement |
|---|---|---|---|
| Jan | IT operators have an expensive triage pain | 10–15 buyer interviews, 3–5 candidate design partners, problem-ranking | Prospects confirm urgent repeatable pain |
| Feb | A new site can onboard safely | Single-tenant connector, install guide, update/rollback, telemetry permissions UI | Measured median install time and failure rate |
| Mar | Investigations save work | 20+ human-reviewed incident reports, real fault categories, correct citations | Accuracy and minutes saved vs baseline |
| Apr | Narrow actions can be safely governed | Lab-only VM create/expire with budgets, policy tests, human-visible decisions | Zero bypass in adversarial tests; successful cleanup |
| May | A business customer can trust it | External security review, customer data flow diagrams, support and incident runbooks | Risk findings closed/accepted with owner |
| Jun | Someone will pay for it | Design-partner conversion, paying pilots where appropriate, churn/usage/support costs | Evidence of repeat use and willingness to pay |
| Jul | Choose funding strategy | Pitch, buyer notes, installation/reliability metrics, unit costs, security report | Go / narrow / bootstrap / raise decision |

**Funding is not a milestone the market owes us.** It is a decision enabled by customer demand, deployment repeatability, retention, security and credible economics. A technically impressive home demo alone may not create a fundable business.

## Instrument product metrics now

Capture at site/week grain: active sites, monitored hosts, fresh signals ratio, incidents investigated, human accepted/rejected hypotheses, time to triage, false positives, model/compute costs, install time, upgrade failures, tickets opened, remediation plan acceptance, support burden and any unsafe-action attempted/blocked. Collect opt-in telemetry only, and avoid exporting personally identifiable or sensitive details from customer environments.

## Rough release criteria for external pilots

- Written agreement defining systems, scope, user roles and permitted telemetry.
- Customer-controlled read-only credentials; no firewall administrator or unrestricted shell agent.
- Signed/reviewed release, rollback, update and revoke procedures.
- Customer-specific data isolation, retention/deletion, secrets handling, audit and export.
- Measured backup/restore and incident response plans for the connector and backend.
- External security assessment or independent review before any privileged beta action.
- Defined owner/contact for support and security vulnerabilities.
- Business insurance, contracting and liability posture reviewed with qualified professionals as pilots scale.

## Sources

- AICPA, SOC 2 description criteria: https://www.aicpa-cima.com/resources/download/get-description-criteria-for-your-organizations-soc-2-r-report
- AICPA November 17, 2026 proposal: https://www.aicpa-cima.com/news/article/aicpa-seeks-feedback-on-proposed-updates-to-soc-2-r-description-criteria
- OWASP MCP Security Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html