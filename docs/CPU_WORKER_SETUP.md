# Orange Pi Prime worker controls

Run these commands on the Raspberry Pi controller from the Gateway checkout. Worker numbers are the last IPv4 octet. SSH host keys must already be verified, and the target hostname must match. Select idle boards for installation or testing. The commands do not add a board to an inference roster.

```bash
cd ~/llm-gateway
python3 tools/cpu_workers.py status {10..17}
python3 tools/cpu_workers.py policy {10..17}
python3 tools/cpu_workers.py install 18
python3 tools/cpu_workers.py check 18
python3 tools/cpu_workers.py bench 18 --seconds 60
```

## Bring up a board

1. Use the Orange Pi Prime H5 image builder or copy the Gateway tools directory for interactive setup. Both paths install the same service, policy and commissioning check. Existing images need the install command after SSH enrollment. The controller installer needs noninteractive sudo and a verified, idle worker. Confirm the board has a heatsink, stable power, and working storage.
2. On first provisioning the image dependency service runs a 32-second four-core arithmetic check before creating the ready marker. Interactive setup runs the same check. The report is stored in `/var/lib/bertha-thermal-check.json`. Normal boots only start the controller. The check command repeats the test on demand and prints JSON.
3. Review peak CPU and GPU temperatures, completed checks, median frequency and cooldown. The best_short_mhz value is the highest frequency with at least 25 samples below the warning threshold, about 3.75 seconds in total. It is an initial observation, not a sustained rating. A failed test means hold the board for review. Check kernel logs for MMC errors separately.
4. Use bench for checked CoreMark batches. It needs the Pi's verified ARM64 binary in `~/cpu-bench/bin/coremark`. For sustained qualification, use 900 seconds. The command prints a summary and saves raw samples in a fresh file under ~/linpack/results. Use --output PATH to select a different new file. Acceptance requires at least one validated batch on each core and completion of the requested duration. Check every worker result for complete status and validated batches. Do not infer qualification from clock speed or one board's results. Separate thermal readiness from storage health and scheduler admission.

## Adjust the curve

Edit [thermal-policy.json](../tools/orange_image/thermal-policy.json) once on the controller. Run install on one idle worker, check it, then install on the remaining idle workers. Run policy to compare deployed files with the source. Changes take effect through a service restart on install. No network mount or controller is required at boot. The service samples both zones locally about ten times per second and leaves Linux cooling trips and the ondemand governor intact.

| Condition | Default action |
|---|---|
| Idle for two seconds | Return to an 816 MHz ceiling while cool. Actual clocks can fall to 480 MHz. |
| Busy and both sensors below 65°C for five seconds | Advance one supported step, up to 1,368 MHz. |
| 65°C to below 70°C | Hold the ceiling. |
| 70°C or higher | Limit to 1,008 MHz, then 816 MHz after five continuous seconds. |
| 80°C or higher | Limit to 648 MHz immediately. |
| 85°C, invalid readings or a sampling fault | Request 480 MHz and lock out managed work for at least 30 seconds. |

A 20°C CPU/GPU difference prevents boosting. A 30°C difference triggers the fault guard. The Linux H5 conversion jumps from 70.552°C to 73.290°C. No separate 75°C rule is added by this service. Raw temperatures are never corrected downward.

## One clock owner

The service owns policy0. Jobs can request a lower maximum through `sudo -n /usr/local/sbin/bertha-thermal limit 816` while keeping stdin open. The strictest live request wins. The controller releases the request when the pipe closes. Use the installed Python helper for workload loops.

```python
import runpy
thermal = runpy.run_path("/usr/local/sbin/bertha-thermal")
with thermal["lease"]() as read:
    state = read()  # Repeat during work and terminate owned processes on failure.
```

The managed benchmark, pipeline and ring clients check the service heartbeat and fault counter. A controller restart or fault aborts monitored work at its next check. The system-wide ceiling also covers unrelated applications, but the service never kills arbitrary processes or powers off the board. Existing per-job safety guards can be stricter. Use an explicit lower request for historical fixed-ceiling experiments.

For diagnosis on a worker, run `systemctl status bertha-thermal`, `journalctl -u bertha-thermal -b` and `/usr/local/sbin/bertha-thermal status`. The RAM status file is `/run/bertha-thermal/status.json`. Stopping the service requests 480 MHz. To restore the previous curve, reinstall its known-good policy and service together. Never raise the ceiling to bypass a fault.
