# Orange Pi compute fleet

See [CPU worker setup and thermal control](CPU_WORKER_SETUP.md) for current bring-up, clock limits, tests and recovery. Thermal results alone do not clear a storage hold.

**December 14 fleet update.** Leave 15 out pending sensor checks and 16 out pending storage checks. A fresh 14B chat stopped before inference on a local shard read error on 16. Its kernel logged repeated MMC read failures. Earlier scores below include 16 and describe historical runs. Do not reuse the default seven-worker roster while 16 is under investigation. The replacement four-board order is 10, 12, 14, 11. Verify identity, storage, temperatures and reservations before use.

**Owner** `llm-gateway`. Historical evidence paths below are relative to `~/benchmarking/results/local/20261213/` on the Pi. For new runs use a new dated folder under `~/benchmarking/results/local/` after verifying the external drive is mounted.

## Project 4 ? Two distinct CPU workloads

For independent jobs use the scheduler and the measured fixture policy
below. For cooperative inference, Benchmarking now has a
[capacity probe](https://github.com/bigbertharig/benchmarking/tree/master/tools/opt07/fit),
[Carillon collective experiment](https://github.com/bigbertharig/benchmarking/tree/master/tools/opt07/ring)
and [Qwen2.5-Coder 14B layer pipeline](https://github.com/bigbertharig/benchmarking/tree/master/tools/opt07/pipeline).
The pipeline supports a selected roster and multi-turn lab chat. Per-board
memory remains separate. Neither summed RAM nor a successful residency
probe guarantees decode speed or a production offer.

The spare-card tooling now includes [image construction](../tools/build_orange_image.py),
[simulation](../tools/orange_image/simulate.sh) and a routable IPv4 wait
during link negotiation. Verify identity, link, reservations and fresh
temperatures for every physical deployment. Historical rosters and exclusions
below describe their own runs. Never infer current eligibility from them.

### Cooperative decode decisions · December 14

Use the [measured rankings and reproducer](https://github.com/bigbertharig/benchmarking/blob/master/results/runtime_experiments/cpu_decode_20261213/README.md) in the Pi Benchmarking checkout at `~/benchmarking/results/runtime_experiments/cpu_decode_20261213/README.md`. Each Orange Pi Prime exposes four Cortex-A53 cores. All seven workers reached four active threads during the 14B control. A sequential stage can leave the other boards waiting. The four-way runner needs direct TCP connectivity on a trusted LAN in addition to controller SSH. Reserve the entire roster for the run. Keep worker 15 excluded pending sensor validation.

- For short 4B chat on 10/12/14/11 at 648 MHz, four threads per board for both phases gave a 3.15 s warm first token. Two prompt and four decode threads led decode at 1.123 tok/s.
- For historical 4B comparisons, two pairs at 816 MHz matched the reference output at 0.851 tok/s. Four-way reached 1.187 with different tokens and cooling pauses.
- For 8B, try four-way at 648 MHz first. The same token history ran at 0.706 tok/s with zero pauses versus 0.404 and 29 pauses at 816 MHz.
- For current 14B use three pairs at 816 MHz with temporary disk shards. Workers 17/11, 10/12, 13/14 handled 15/19/14 layers. They reached 0.206 tok/s, answered 4 then 7 and had no pauses. The RAM attempt hit the swap guard. Direct shared reads caused long page waits.
- The earlier seven-worker 816 MHz hybrid used 17 alone, then 11/12/13/14 together, then 16/10 together. It reached 0.219 tok/s with no pauses in the short decode test. Keep the lab runner isolated from production scheduling.

Recheck board health and link rates before every deployment. Next compare sustained prompts and single-host CPU controls. These short runs used temporary ceilings and did not measure frequency residency.

Work from the Pi Gateway checkout. This brief owns fleet operating decisions. Check [scheduler bring-up](FLEET_SCHEDULER_BRINGUP_20261202.md), active claims and board health. Benchmarking owns comparisons. Keep large evidence on the mounted drive and preserve unrelated leases. Worker images stay outside Git.

## Operating decision · December 13, 2026

Start with **28 shards and one slot per healthy board** for the 6,374-file language-facts fixture. Keep worker 15 excluded pending sensor validation. Worker 10's address now responds with a changed SSH host key. Verify identity independently before admission. Six boards remain candidates, subject to fresh health and occupancy checks. Eight-board scaling is still open.

- The pod has eight Orange Pi Prime boards with four Cortex-A53 cores and 2 GB RAM each. Two groups of four share gigabit switches with separate uplinks. Measure placement effects before changing the network.
- Pass `--max-start-temp-c 65` to the Pi runner for fixed or discovered workers. Missing, invalid or over-limit readings exclude a worker from new assignments. With no eligible workers the run fails before database creation. Existing leases survive. The option is off by default.
- For the Pi runner, add `--max-run-temp-c 80` to check workers during dispatch. Stop new assignments on a bad or eight-second-old sample and redistribute only unclaimed jobs. Two readings at or below the startup limit allow reentry. A busy shard finishes. Keep independent monitoring with the 90 °C campaign stop.
- Use `--require-all-nodes` for matched trials. Default admission can continue with fewer boards. Use `--reserve-workers` with node IDs matching hostnames for cooperating controllers on the same ext4 volume. Check running workers first. Reservations cannot stop unrelated software or an orphaned remote process.
- To recover, verify the old controller is gone and reuse its manifest, run ID, output paths and database. Allow for the original timeout plus 30 seconds with `--resume-wait-seconds`. Do not start a duplicate job. The adaptive policy caps historical slot estimates at live memory limits. Keep multi-slot trials guarded.

### Matched six-board sustained runs

| Layout | Verified batches | First-attempt shards | Phase time | Source MB/s | Median dispatch + merge | Peak |
|---|---:|---:|---:|---:|---:|---:|
| 28 shards (`project/results/fleet/20261213-continuous/README.md`) | 17 | 476 | 921.32 s | 1.466 | 47.49 s | 86.65 °C |
| 56 shards (`project/results/fleet/20261213-continuous-56/README.md`) | 16 | 896 | 941.74 s | 1.350 | 51.04 s | 87.37 °C |

The matched comparison (`project/results/fleet/20261213-continuous/comparison.json`) uses workers 11, 12, 13, 14, 16 and 17. The 28-shard phase delivered 8.6% higher throughput including cooldown, merge and verification. It ran first. Repeat in reverse order to assess order effects. All 33 merges matched the 346,796-fact serial reference. The controller audited 22,285 samples with a maximum recorded intersample gap of 0.506 s.

Use the continuous harness (`project/results/fleet/20261213-continuous/matrix.py`) and its pinned controller modules for this comparison. Copy to a fresh uniquely named run folder so it cannot overwrite completed trials. It imports the campaign helpers and board sampler from `~/benchmarking/results/local/20261213/campaigns/cpu-swarm-20261213/overnight/`. The earlier 28-shard trial (`project/results/fleet/20261213-sustained-28/README.md`) is excluded. Worker 17's first preflight sample reached 90.568 °C before batch 14. The controller had only checked the latest sample. The revised reader retains the first fault through cleanup. All six streams stay open across preflight, dispatch, merge and cooldown.

### Which execution path to use

- For latency on the 212-file fixture, use the controller Pi when available. Three local controls (`project/results/fleet/20261213-lease-recovery/serial-1.json`) took about 1.12 seconds each. The fastest guarded six-board median was 3.62 seconds. Offload when the controller needs to remain free. No energy measurements were available.
- For repeated runs use the `llm_gateway.fleet_ssh.worker_connections` context with `--ssh-control-dir` and `--reserve-workers`. Keep the pool open across batches and allow temperatures to settle before startup checks. For isolated runs `--reuse-ssh` still opens fresh connections at invocation time. In the nine transport attempts (`project/results/fleet/20261213-ssh/README.md`), the three pre-opened runs passed and six fresh-start attempts exceeded the startup temperature threshold.
- For short jobs, three-second probes can miss peaks. Use pooled SSH for `--temp-poll-seconds 1`. Compare six sampling trials (`project/results/fleet/20261213-fast-probes/README.md`) before choosing a faster interval. Retain the independent monitor.

### Private worker provisioning

The manual setup and image builder use a separate site JSON file. Start from
[the example](../deploy/worker-site.example.json). Save the private file as
`~/.config/llm-gateway/worker-site.json` with permissions 0600 or supply
`--site /absolute/private/worker-site.json` on the machine running the tool.
For interactive root setup pass the path explicitly. Keep the file and
generated media outside the repository.

Choose the account for UID/GID 1000, the site's actual NFS export and a
readable file relative to the export for the readiness check. The mount
is derived as `/media/ACCOUNT/shared`. Record the stock image ED25519
fingerprint for the fresh-identity check. It is distinct from the new
board fingerprint verified independently for `--expected-host-key`.
The image builder defaults to no passwordless sudo grant. The optional
`passwordless_sudo` flag grants unrestricted root access to that account
when explicitly enabled. This is a board-specific workflow for the pinned
Armbian image. Do not run it on a GPU host.

### Worker software and spare cards

Seven-worker software audit (`project/results/fleet/20261213-worker-image/README.md`) · Spare-card kit (`campaigns/worker-image/README.md`). Workers 11–17 have matching package versions, kernel, Python, enabled units, DHCP, NFS and analyzer entrypoint. All seven have distinct machine IDs and SSH host keys. Keep the six-board load policy until worker 15 passes sensor checks. The clean Armbian candidate uses a newer kernel. The worker 10 candidate card (`project/results/fleet/20261213-worker-image/README.md`) passed write and full image readback. The previous card contents were overwritten. First boot, console identity verification, setup and live acceptance remain pending. Keep the other seven cards unchanged.

### Post-cycle network

Boot checks and negotiated speeds (`project/results/fleet/postcycle-20261213T213224Z/README.md`) · Four boards each on A and B, both uplinked to C. The controller, GPU rig and 100 Mb/s router connect to C. Controller traffic to the workers is directly connected. The router does not set local switch speeds. Exact board membership and A/B uplink rates still need confirmation.

### Inventory before starting

Check the transfer and link report (`project/results/fleet/20261213-transfer/README.md`). Run `tools/diagnose_cpu_fleet.py` with `--check-hostnames --require-all-nodes --expect-link-mbps 1000` and the selected node list. Exit 1 preserves observations and flags missing or slow links. After the power cycle workers 11, 12 and 14 negotiated 100 Mb/s full duplex. Workers 13, 15, 16 and 17 negotiated gigabit. Worker 16 had 20 historical link drops before reboot. Keep 11, 12 and 14 eligible for independent CPU jobs, check cables and ports when attended and confirm the switch map before network changes.

## Experiment queue

1. **Board health** · December 13 inventory (`project/results/fleet/20261213-health/20261213T191650Z.log`) confirms workers 11–14, 16 and 17. Worker 10 failed neighbor resolution before the power cycle. The address now responds, with a different SSH host key. Check physical identity and link locally. Worker 15 exposes its CPU thermal zone a second time through hwmon. This is the same sensor. After three negative readings, compare with an independent probe at idle and under guarded load before rejoining.
2. **Scaling** · Recheck the matched 56 then 28 order when practical. Keep cold and warm trials separate. Pin the same snapshot, shard plan and serial hash across 1, 2, 4, 6 and ultimately 8 boards. Record actual participants, wall time including merge, bytes/s, RAM, thermal traces, stops and energy where measured. Repeat sustained runs with cooldown included. Calibrate adaptive slots only after a safe multi-slot run.
3. **Overheads** · Separate local staging, verification and reuse. Confirm which physical switch serves each board before interpreting same-switch and cross-switch measurements. Test an independent restore before storage changes.
4. **Routing and isolation** · Compare `cpu_single` and `cpu_swarm` by latency, energy and availability. Keep concurrent controllers off the same hardware. Extend advisory reservations to pod-wide ownership before cooperative inference (`benchmarking/docs/INFERENCE_RESEARCH.md`).

## Controller checkpoints

| Gateway commit | Change | Verification |
|---|---|---|
| `12d028e` | Final comparison and recovery kit | 113 restored tests (`project/results/fleet/20261213-restore/guard/restore.log`) and terminal receipt (`project/results/fleet/20261213-restore/guard/terminal.json`) |
| `6295eaf` | Continuous monitoring with a latched stop | 186-trace replay (`project/results/fleet/20261213-continuous/replay.json`) and both matched phases |
| `8ad52e0` | Strict inventory warnings and link rates | 103 targeted tests (`project/results/fleet/20261213-transfer/tests.log`) and 103 restored tests (`project/results/fleet/20261213-restore/latest/restore.log`) |
| `c28ee9d` | Faster pooled probes and peak reporting | 96 tests (`project/results/fleet/20261213-fast-probes/tests.log`) and isolated source restore (`project/results/fleet/20261213-restore/README.md`) |
| `16bceeb` | Private SSH reuse within and across batches | 90 tests (`project/results/fleet/20261213-ssh/tests.log`) and live transport results (`project/results/fleet/20261213-ssh/README.md`) |
| `3840a64` | Hostname verification and exclusive board reservations | 85 tests (`project/results/fleet/20261213-reservations/tests.log`) and cross-process contention, abrupt exit and reacquisition (`project/results/fleet/20261213-reservations/lock-probe.json`) |
| `7fdb6c8` | Shell temperature probe and strict cohort option | 82 tests (`project/results/fleet/20261213-probe/tests.log`) and live lease recovery below |
| `b496cb4` | Manifest-scoped claims, bounded restart wait and cancellation races | 73 tests (`project/results/fleet/20261213-lease-recovery/tests.log`) |
| `f7e6d8c` | Runtime temperature checks, draining and two-sample reentry | 66 tests (`project/results/fleet/20261213-runtime/tests.log`) |
| `52230d6`, `7aa53f6` | Rolling dispatch, memory and startup admission, restart between claims | Earlier restart (`project/results/fleet/20261213-live-resume/summary.json`) |

### Restart with an active lease

The guarded recovery (`project/results/fleet/20261213-lease-recovery/summary.json`) stopped a private runner after worker 12 wrote a real artifact but before Gateway committed it. Workers 13 and 14 resumed. Worker 13 drained at 80.404 °C after four successful shards. Worker 14 completed ten. The runner slept 27.258 s waiting for the old lease, then recovered the missing shard. Gateway accepted 14 unique results from 15 attempts. The old token returned HTTP 409 and the merged 18,504 facts matched the reference. No machine or service restarted.

Harness (`project/results/fleet/20261213-lease-recovery/verify.py`) · Terminal receipt (`project/results/fleet/20261213-lease-recovery/terminal.json`). Earlier attempts remain visible. Worker 17 failed admission twice and worker 16 hit the runtime cooldown timeout. Retain these stops when evaluating availability. The original Python sensor probe incurred extra process startup on the board. The current fixed shell probe still uses SSH.

## Evidence and decisions

| Experiment | Observed result | Decision |
|---|---|---|
| Sustained 56-shard run (`project/results/fleet/20261213-sustained/README.md`) | 15 batches in 944.317 s with 840 first-attempt claims and 1.26 MB/s including cooling and verification. Peak 88.54 °C, 322 drains and 280 reentries. | Do not compare this directly to the earlier seven-board run with different guard settings. |
| Warm transport scaling (`project/results/fleet/20261213-warm/README.md`) | 24 verified trials and 336 unique first-attempt results across the trials. Guarded medians including merge were 10.13, 6.03, 3.98 and 3.62 s on 1, 2, 4 and 6 boards. | Six boards reached 2.80× the one-board rate. |
| Large fixture (`project/results/fleet/20261213-full/README.md`) | Four six-board batches verified 168 shards. The scheduler drained boards 20 times and readmitted them 13 times. Every batch matched 346,796 serial facts. Including preflight and verification, 1.55 MB/s across 205 s. | Keep both 28 and 56 shards in comparison. |
| Short runs and recovery (`project/results/fleet/20261213/README.md`) | 212 files, 14 shards, 18,504 facts. Two-slot dispatch medians for 1/2/4/7 boards were 7.83/5.28/4.12/3.82 s. Concurrent SSH close cut the seven-board time from 6.97 s. Recovery accepted 14 of 15 attempts and rejected a stale result with HTTP 409. | Keep rolling refill and concurrent close. Short timings exclude merge. |
| Sustained matrix (`project/results/fleet/20261213-overnight/report/README.md`) | 42 verified trials and seven guard stops. 79,451,891 bytes, 6,374 files and 346,796 facts per full batch. Seven boards at one slot, 56 shards, sustained 2.18 MB/s including merge over 15 minutes. Every uniform two-slot mode stopped before one batch finished. | One slot for long runs. |
| Cooldown and staging (`project/results/fleet/20261213-overnight/report/followups.md`) | 93 verified language-fact batches across the campaign, including the matrix. Cooling to 65 °C gave 1.72/1.67 MB/s for 28/56 shards over 15 minutes. Both mixed trials tripped on worker 16. Three-board shared/local reads took 56.86/48.41 s with two samples each. Staging and verification took 52.67 s. A later block stopped early. | Test reuse before paying the staging cost. |
| Index control (`project/results/fleet/20261213-overnight/report/index-summary.json`) | Six SQLite runs verified. Fresh Pi 5 serial took 2.32 s versus 7.67 s plus 1.27 s merge on six boards. | Keep small index jobs local. |
| Startup admission (`project/results/fleet/20261213-start-temperature/summary.json`) · tests (`project/results/fleet/20261213-start-temperature/tests.log`) | A 1 °C limit excluded workers 12 and 17 before database creation. At 65 °C both passed at 59.238 and 58.523 °C. All 14 attempts succeeded and the merged facts matched the serial SHA-256. 53 tests passed. | Use the opt-in check alongside continuous monitoring. |

## Earlier recovery between claims

Restart regression and patch (`project/results/fleet/20261213-resume/README.md`) · 55 tests passed. A reused database could strand unclaimed shards on a worker excluded at startup. Matching resubmissions now move to an admitted worker or queue until capacity returns. Running leases and unrelated assignments remain intact. The live restart (`project/results/fleet/20261213-live-resume/summary.json`) then passed on Gateway `52230d6`. Worker 12 completed one shard. The test runner intentionally exited with code 73 between claims. A fresh runner using only worker 17 recovered the pending assignment and completed 13 shards. The merge matched the serial hash with 18,504 facts and 14 total attempts. The worker change was explicit, with no forced overheating or service restart.

Guarded harness (`project/results/fleet/20261213-live-resume/verify.py`) · Checksums (`project/results/fleet/20261213-live-resume/SHA256SUMS`). For a repeat use a fresh uniquely named evidence directory containing the harness. Its name also selects a new isolated directory under the shared analyzer runs. Use controller timestamps for ordering because board wall clocks differ.

## Exclusions and recovery

The initial pilot (`project/results/fleet/20261213-runtime/README.md`), strict cold runs (`project/results/fleet/20261213-matched/README.md`) and fresh-connection comparison (`project/results/fleet/20261213-transport/README.md`) stopped early. Each preserves the attempted cohorts and failures. The 24-run warm comparison stands on its own. Fresh and warm setups have different admission behavior.

## Reproduction and ownership

Gateway owns scheduling in `~/llm-gateway`. Inspect `tools/run_analyzer_swarm.py`, `tools/diagnose_cpu_fleet.py`, `src/llm_gateway/fleet.py` and `docs/FLEET_SCHEDULER_BRINGUP_20261202.md`. Use Git history for current changes. The tested recovery kit (`project/results/fleet/20261213-restore/README.md`) covers the code through `12d028e`. The initial cumulative patch (`project/results/fleet/20261213-resume/gateway-fleet.patch`) captures the fleet changes committed as `52230d6` against the recorded base (`project/results/fleet/20261213-resume/gateway-base.txt`). Compare tested source hashes (`project/results/fleet/20261213-resume/tested.sha256`) before replaying. The delivery manifest (`project/results/fleet/20261213-resume/SHA256SUMS`) covers the patch and receipts.

Harness owns workload fixtures. The extractor deployment was `~/github-analyzer` at `b5813a2`. Shared runs live under `/media/bryan/shared/analyzer-runs`. Inspect `~/benchmarking/results/local/20261213/campaigns/cpu-swarm-20261213/overnight/campaign.py` for monitoring and checkpoint recovery. After interruption, check active jobs and scratch state before resuming.

## Workload backlog

Prioritize independent tasks with small inputs or reusable local data. Candidates include document deduplication, research fetches under shared quotas, ARM builds and tests, infrastructure checks, geospatial jobs, parameter sweeps, sensors, private AI services and distributed computing lessons.

Applications (`project/sources/06_CPU_CLUSTER_APPLICATIONS.md`) · Home infrastructure (`project/sources/05_HOME_CLOUD_INFRASTRUCTURE.md`) · Architecture (`project/sources/01_ARCHITECTURE_DIRECTION.md`)
