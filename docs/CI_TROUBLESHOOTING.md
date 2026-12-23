# CI status and recovery

**Update November 25, 2026: root cause confirmed.** Jobs are now allocated but fail at startup with the annotation: *"The job was not started because recent account payments have failed or your spending limit needs to be increased. Please check the 'Billing & plans' section in your settings."* This is an account-level billing/spending-limit condition, not a workflow, runner or code defect. Recovery:

1. Open GitHub **Settings → Billing and plans → Spending limits** (user or org level as applicable).
2. Resolve the failed payment or raise the Actions spending limit above zero for private-repo minutes.
3. Rerun the latest workflow on `main`; both the `windows-desktop` and `unit-and-contract` (3.11 and 3.12) jobs must execute steps and pass.
4. Keep treating green CI as a release blocker until then; local validation (below) is the interim gate.

---

**Original November 22, 2026 observation:** the GitHub Actions workflow check failed **before a runner was allocated**. The jobs contained **no steps** and their `runner_id` was `0`. This was *not evidence that Python tests passed or failed*. The repository is private; Actions account/organization policies, billing/usage entitlements, runner availability and other GitHub-side conditions are checked from the Actions UI.

To troubleshoot in GitHub:
1. Open [Actions workflow history](https://github.com/0xhackerfren/Project-WATCHKEEP/actions) and inspect the error banner and annotations for the failed run.
2. Check repository **Settings → Actions → General** to ensure workflows and hosted runners are permitted.
3. Check account/org GitHub Actions usage/billing and whether the private repo can run hosted jobs.
4. After resolving the runner issue, rerun the latest workflow; ensure both Python 3.11 and 3.12 jobs actually execute **and pass**.
5. Verify that MCP SDK v2 installation and `build_mcp()` tool registration pass; do not mark CI green based only on workflow existence.

Meanwhile, use the no-network local fallback:

```bash
python scripts/local_smoke.py
```

This runs unit tests in fixture mode using the local Python standard library and checks for a correctly labeled simulation snapshot. It cannot prove that the official MCP SDK, Proxmox API token, pfSense VLANs or physical rollback actually work. **CI remains a release blocker until successful execution is verified.**
