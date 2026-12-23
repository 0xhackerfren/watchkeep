# Portfolio demonstration plan — WATCHKEEP read-only private beta

Goal: communicate *autonomous security engineering with measurable constraints*, not simply another MCP connection demo.

## 5-minute safe demonstration (before hardware)

1. Show `watchkeep snapshot` in **fixture** mode, explicitly labeled `simulation: true`.
2. Show `watchkeep doctor`: secrets are not exposed, and the command makes no network calls.
3. Show the MCP server offers only read tools; inspect the `tests/test_mcp_sdk.py` negative registration test.
4. Show a synthetic malicious VM name/log line; the command string remains data and does not create a new tool permission.
5. Show `watchkeep snapshot --live` **only in a controlled environment with credentials provisioned**; missing endpoint returns `UNKNOWN`, not a fixture or false green.
6. Show the topology, rollback gate and expected G0/G1 hardware verification record.

## After physical migration

A stronger demo records a real pfSense config restore and VLAN parity checks, successful Wazuh telemetry ingestion, a scoped PVE token and a permitted-vs-denied access test on a disposable VM, followed by an evidence-backed incident investigation.

Mark every screenshot/video as `fixture demo`, `live lab telemetry`, or `design proposal`. Never post actual household addresses, client assets, credentials or private packet captures.

## KPIs for six-month beta

- Time from clean install to first useful observation
- Fraction of incidents backed by reconstructable evidence
- False positive rate and false confidence rate (UNKNOWN represented as healthy is severe)
- Mean time to detect and human time saved per incident
- Installer and permissions support minutes per environment
- Backup and rollback success (not mere scheduled backup status)
- Operator confidence with human approval, least-privilege and availability

An investor-ready claim needs real pilots and repeatable metrics, not only an attractive dashboard.
