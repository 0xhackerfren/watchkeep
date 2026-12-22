# Hardware strategy: desktop compute, measured capacity and independent recovery

**Accepted planning baseline:** December 6, 2026. Applies to the WATCHKEEP home lab. Actual host model, memory, NICs, disks, UPS and camera count must be inventoried privately before changing allocations.

## Decision

Continue using the existing desktop-class Proxmox host. No current evidence justifies purchasing enterprise server hardware. Add capacity or move workloads only when measured contention, a required hardware feature, or an availability objective warrants it.

This is a home-lab decision. Proxmox recommends high-quality server equipment for production deployments [1]. Customer production architecture must be sized and reviewed independently. Desktop hardware does not provide the support, component qualification or availability guarantees of an enterprise platform.

## Deployment roles

| Role | Initial placement | Growth path |
|---|---|---|
| Routing and firewall | Existing pfSense VM on Proxmox | Separate efficient firewall host if hypervisor maintenance outages become unacceptable |
| Persistent services | Dedicated desktop-class Proxmox host | RAM/storage upgrade or separate service host after measurement |
| WATCHKEEP bootstrap | Windows workstation | Always-on Mac mini or dedicated local runtime host for phase 2 |
| Inference / research | Workstation GPU or suitable local model host | Select model size and concurrency within measured memory/latency budget |
| Primary storage | Lightweight NAS VM initially if suitable | Independent NAS when capacity or fault-domain separation warrants it |
| Backups | Physically independent destination | Verified restore target and separate protected copy for important data |
| External heartbeat | Device outside the monitored Proxmox host | Check services from an independent host; record shared power/network dependencies |

The dedicated Proxmox desktop and the Windows daily-use workstation are different logical roles; verify whether they are physically distinct. A NAS VM, backup VM or monitor on the same host shares its failure domain. The Mac mini is not a replacement Proxmox node by assumption, and its memory is not interchangeable with hypervisor RAM.

## Workload sizing

Values below are initial planning envelopes, not benchmark results, reservations or universal requirements. Verify guest use, host memory pressure and latency under concurrent load before adding workloads.

| Workload | Starting envelope | What determines the real requirement |
|---|---|---|
| pfSense | 2 vCPU, 4 GiB | Traffic mix, VPN, state count, NIC/driver and enabled packages |
| Suricata on pfSense | Included in firewall budget initially | Rule set, inspected interfaces, packets/sec, capture mode and drops; may exceed that budget |
| Lightweight Debian NAS | 2 vCPU, 3 GiB, data disks sized separately | Filesystem/cache, concurrent clients and write pattern; not a TrueNAS/ZFS sizing rule |
| Wazuh all-in-one | 4 vCPU, 8 GiB as a starting reference | Event rate, indexing and retention; official quickstart lists this for 1–25 agents [2] |
| Tailscale | 1 vCPU, 1 GiB provisional | Encrypted throughput and route use |
| Availability monitor | 1 vCPU, 1 GiB provisional | Probe count and retention |
| WATCHKEEP collector | Separate host preferred in phase 2; initially budget 1–2 GiB excluding inference | Poll frequency, evidence retention and queue limits; benchmark before committing |
| NVR | Size after one-camera pilot | Stream bitrate, retention, decoding, detection model and acceleration |
| AD/Kubernetes/research VMs | Start on demand | Guest count and workload; no permanent resource claim over essential services |
| Local inference | Outside initial hypervisor budget | Model weights, context/KV cache, quantization and concurrent requests |

For a **verified 32 GiB** Proxmox host, the five base guests above total 17 GiB (4 + 3 + 8 + 1 + 1), leaving 15 GiB for host overhead, caches and unallocated headroom. That remainder is not all disposable VM capacity. NVR, ZFS, GPU inference and labs are not included. CPU allocations share physical cores and do not establish simultaneous throughput.

Keep current RAM if pressure is low. Consider 64 GiB only when sustained usage or planned concurrent guests justify it and the board supports it. 128 GiB is an optional expansion, not a baseline purchase. Review motherboard limits, compatible DIMMs and actual usable capacity first.

## NVR and storage budget

Verify each Tapo model/firmware supports the required stream and local authentication; do not assume every camera exposes RTSP. Start with one camera. Recording, video decoding and object detection are distinct costs. Frigate recommends accelerated video decoding; passthrough/device access must be validated for the chosen deployment [3][4]. No discrete GPU purchase is required by this plan.

For continuous recording, approximate payload storage using decimal units:

`GB/day = sum(average recorded stream Mbps) × 10.8`

`retained TB = GB/day × retention days / 1000`

Example only: four cameras averaging 4 Mbps each produce about 172.8 GB/day, or 2.42 TB over 14 days. Adding a provisional 25% allowance gives about 3.03 TB before filesystem-reserved space and RAID/mirror capacity loss. Measure real variable bitrate; event-only recording needs a measured duty cycle. Do not treat this example as an inventory or a disk purchase recommendation.

Separate camera retention from VM disks and SIEM indices using explicit quotas/datasets or storage volumes. A full recording volume must not fill the firewall/host filesystem. Test NAS-unavailable behavior, reconnect, segment playback and retention cleanup with disposable footage. Log lost recording intervals. Do not send camera credentials or footage to model prompts.

## When enterprise features help

| Feature | Benefit | Decision criterion |
|---|---|---|
| ECC memory | Corrects supported memory errors | Valuable for integrity-sensitive storage; verify CPU, board, DIMM and firmware support together |
| IPMI/iDRAC/iLO | Independent power/console access | Remote recovery has enough value to justify it; isolate management access |
| Redundant PSUs | Survive a PSU failure | Can help on one circuit; independent feeds additionally reduce upstream power risk |
| Enterprise SSD / power-loss protection | Endurance and write durability | Measured sustained writes and recovery requirements justify the specific drive |
| Hot-swap bays / HBA | Serviceability and disk expansion | Actual bay count, direct disk access and replacement requirements |
| More PCIe lanes / memory channels | Expansion and throughput | Required GPUs, NICs or disks exceed platform limits |
| Dual sockets | Core/memory capacity | Measured workload cannot be met more efficiently on a simpler platform |

ECC is not a substitute for backups, checksums or restore testing. A redundant PSU is not a UPS. RAID/mirroring improves some failure tolerance but does not recover an authorized deletion or a lost host. Brand alone does not qualify a NIC: verify chipset, driver, queue behavior and performance. Netgate specifically identifies CPU/NIC/traffic mix as sizing factors [5].

## Upgrade priorities and triggers

1. Inventory current hardware, utilization, failure dependencies and usable backups. Do this before buying parts.
2. Address missing recoverability: off-host encrypted configuration/data backups, tested restoration and a UPS sized for the measured critical load. Keep the existing cold pfSense recovery drive until the replacement path is verified.
3. Add RAM or storage when measurements show pressure. Storage expansion must include retention and backup capacity.
4. Improve network speed only if measured transfers or backups miss a target because of link saturation. Confirm both endpoints, disks and switch can benefit before buying 2.5/10 GbE.
5. Add a separate firewall or second compute host when maintenance/failure downtime is a demonstrated problem.
6. Buy enterprise components when a required feature or support objective remains unmet.

Initial **operator-tunable warning thresholds**, requiring investigation rather than automatic purchases:

| Signal | Initial trigger | Required investigation |
|---|---|---|
| Host memory | Available memory below 20% for 15 minutes, or swapping correlated with guest latency | Identify active guests/caches; constrain labs; validate counters before upgrading |
| CPU | Above 80% for 15 minutes with service impact | Identify load; check scheduling/contention and packet drops |
| Storage | Above 75% used, or forecast under 14 days to exhaustion | Include thin-pool data/metadata and snapshots; review retention/backup growth |
| I/O | Latency or queueing exceeds the recorded service baseline during backups/recording | Isolate high-write workloads; test scheduling and disks |
| Firewall | Agreed throughput/latency target missed or capture drops under representative traffic | Inspect NICs, rules and VM contention before replacing platform |
| Network | Link saturation correlates with missed backup/transfer window | Verify endpoint and storage bottlenecks |

Collect at least seven representative days, including a backup and normal peak use. These are planning criteria; current adapters do not yet collect or evaluate all of them. Store evidence privately with host, timestamp, source, units, sample duration and confidence. Never infer health from a missing metric.

## Availability and recovery

One Proxmox host with pfSense means a host reboot interrupts household routing. Accept that explicitly during the lab stage, record a maintenance window and test local-console recovery. A separate firewall reduces that coupling but introduces its own patching and recovery tasks; migration is a separately reviewed change.

A second Proxmox node provides maintenance/restore capacity, not automatic HA. HA needs a supported quorum design, fencing/watchdog behavior, sufficient remaining capacity, reachable VM storage and tested network mapping [6]. Do not deploy a complex storage cluster solely to make the home lab resemble a data center.

Proxmox Backup Server can be useful, but a PBS VM with datastore only on the same physical host/disk does not provide host-loss recovery. Size and test an independent destination. Validate the exact firmware/platform's power-restoration behavior and UPS shutdown sequence; the agent must not be required for graceful shutdown.

Record explicit, initially **unmeasured** recovery objectives for routing, NAS data, agent state and camera recordings. For each, identify backup scope, latest recoverable point, restore destination, dependency order, test date and actual recovery time. A backup-job success is not a restore test. Keep household-critical operation independent of model inference and stop optional labs before essential services under contention.

## Sources and limits

Official documentation consulted December 6, 2026; these support platform constraints, not measured capacity of the current equipment. Recheck version-specific requirements before deployment.

1. [Proxmox VE hardware requirements](https://proxmox.com/en/products/proxmox-virtual-environment/requirements): guest memory is additional to host needs; passthrough needs compatible hardware.
2. [Wazuh quickstart](https://documentation.wazuh.com/current/quickstart.html): initial all-in-one resource reference; noisy syslog can exceed agent-count estimates.
3. [Frigate installation planning](https://docs.frigate.video/frigate/planning_setup/): video pipeline and storage choices.
4. [Frigate video decoding](https://docs.frigate.video/configuration/hardware_acceleration_video/): acceleration options and requirements.
5. [Netgate hardware sizing](https://docs.netgate.com/pfsense/en/latest/hardware/size.html): workload-specific throughput and NIC considerations.
6. [Proxmox HA manager documentation source](https://github.com/proxmox/pve-docs/blob/master/ha-manager.adoc): quorum, storage, watchdog and HA prerequisites.
