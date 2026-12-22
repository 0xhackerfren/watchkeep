# Wazuh manager agent connectivity — WATCHKEEP integration

**Not yet connected to any live deployment.** WATCHKEEP currently reads `GET /agents?limit=100&select=status` on a **Wazuh manager API** origin. This counts sampled agent connection states; it does **not** search the Wazuh indexer or read security alerts. Wazuh stores event alerts in the separate `wazuh-alerts*` index, which needs a separately authorized, bounded indexer adapter later.

## Operator steps (after Wazuh is installed)

1. Deploy Wazuh in an appropriately isolated Servers VLAN, budget roughly 8 GiB RAM/4 vCPU and restrict index/retention growth so it cannot starve pfSense.
2. Test with a small authorized agent set (Windows, Mac, Linux). Verify Wazuh dashboard alerts and manager agent connection states separately.
3. Create a dedicated Wazuh **read-only API identity** with only `agent:read`/matching RBAC permissions necessary for `GET /agents`. Do not reuse dashboard administrator credentials or permit active response.
4. Obtain a short-lived JWT for this service identity **through protected credential handling**, not a copy/paste into Git, shell history or an LLM prompt. Wazuh's API requires a JWT on requests and tokens expire; automatic credential renewal is a known pending engineering task.
5. Install a trusted TLS CA, do not set `verify=False` or use `curl -k` in the deployed integration. Only the Mac's scoped collector should reach API port 55000 from its allowed management segment.
6. Operator config (local protected process environment; examples only):

```bash
WATCHKEEP_WAZUH_ENDPOINT=https://wazuh.example.invalid:55000
WATCHKEEP_WAZUH_JWT=<protected-short-lived-jwt>
WATCHKEEP_WAZUH_CA_FILE=/path/to/trusted-wazuh-ca.pem
```

7. Run a **single** `watchkeep snapshot --live` and check that `wazuh.agent_summary` is source-attributed with counts, `partial`, and `total_affected_items`. The endpoint returns at most 100 records; partial pages must **not** be presented as complete status.
8. Revoke/expire the token and check that this source becomes UNKNOWN, without a fabricated "all agents healthy" verdict.

## Indexer alert integration (subsequent PR)

Use a read-only Wazuh indexer role, time-bound fixed queries, server-side field filters, max hits, small response and egress restrictions. Do not allow an LLM to supply unbounded OpenSearch DSL, arbitrary index names, arbitrary URLs, or active-response commands.

References:
- https://documentation.wazuh.com/current/user-manual/api/getting-started.html
- https://documentation.wazuh.com/current/user-manual/agent/agent-management/listing/listing.html
- https://documentation.wazuh.com/current/user-manual/indexer-api/use-case.html
