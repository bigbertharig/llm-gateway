#!/usr/bin/python3
"""Local thermal governor and commissioning check for Orange Pi Prime H5."""
import json
from contextlib import contextmanager
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

BASE = Path("/sys/devices/system/cpu/cpufreq/policy0")
CAP = BASE / "scaling_max_freq"
RUN = Path("/run/bertha-thermal")
STATUS = RUN / "status.json"
ZONES = [Path(f"/sys/class/thermal/thermal_zone{i}") for i in range(2)]
STEPS = (648,816,960,1008,1104,1200,1296,1368)

CONFIG = Path("/etc/bertha-thermal.json")


def load_policy(path=CONFIG):
    cfg=json.loads(path.read_text())
    temps=["recover_c","watch_c","slow_c","cutoff_c"]
    clocks=["slow_mhz","warm_mhz","watch_mhz","max_mhz"]
    if set(cfg)!=set(temps+clocks+["step_seconds","hot_seconds","idle_mhz"]) or any(type(v)!=int for v in cfg.values()):
        raise ValueError("Expected exactly the documented integer thermal settings")
    values=[cfg[k] for k in temps]
    if not (40<=values[0]<values[1]<values[2]<values[3]<=85 and values[2]<=80):
        raise ValueError("Invalid thermal thresholds")
    limits=[cfg[k] for k in clocks]
    if limits!=sorted(limits) or any(x not in STEPS for x in limits+[cfg["idle_mhz"]]):
        raise ValueError("Invalid H5 clock steps")
    if not limits[0]<=cfg["idle_mhz"]<=limits[2] or not 1<=cfg["step_seconds"]<=60 or not 1<=cfg["hot_seconds"]<=60:
        raise ValueError("Invalid idle or timing settings")
    return cfg


def govern(c,g,cap,now,since,hot_since,cfg):
    hot=max(c,g)
    if not all(math.isfinite(t) and 5<t<130 for t in (c,g)):
        return "invalid",480,None,None
    if hot>=cfg["cutoff_c"]:
        return "cutoff",480,None,None
    if abs(c-g)>=30:
        return "invalid",480,None,None
    if hot>=cfg["slow_c"]:
        return "slow",cfg["slow_mhz"],None,now
    if hot>=cfg["watch_c"]:
        if hot_since is None: hot_since=now
        limit=cfg["warm_mhz"] if now-hot_since>=cfg["hot_seconds"] else cfg["watch_mhz"]
        return "watch",min(cap,limit),None,hot_since
    if hot>=cfg["recover_c"] or abs(c-g)>=20:
        return "hold",cap,None,None
    if since is None: since=now
    if now-since>=cfg["step_seconds"] and cap<cfg["max_mhz"]:
        return "ramp",STEPS[STEPS.index(cap)+1],None,None
    return "steady",cap,since,None


def sensors():
    return [int((z/"temp").read_text()) / 1000 for z in ZONES]


def verify():
    if Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") != b"Xunlong Orange Pi Prime":
        raise RuntimeError("Unsupported board")
    if [(z/"type").read_text().strip() for z in ZONES] != ["cpu-thermal","gpu-thermal"]:
        raise RuntimeError("Unexpected thermal zones")
    if not 0 < int((ZONES[0]/"trip_point_0_temp").read_text()) <= 75000:
        raise RuntimeError("Missing kernel thermal protection")
    available = set(map(int,(BASE/"scaling_available_frequencies").read_text().split()))
    if not {480000, *(v*1000 for v in STEPS)} <= available:
        raise RuntimeError("Unexpected H5 clock table")
    if (BASE/"scaling_governor").read_text().strip() != "ondemand":
        raise RuntimeError("Expected ondemand governor")


def clocks():
    with Path("/proc/stat").open() as f:
        counts = list(map(int,f.readline().split()[1:9]))
    return sum(counts), sum(counts[3:5])


def ceiling(mhz):
    if mhz not in (480,*STEPS):
        raise ValueError("Unsupported frequency")
    CAP.write_text(str(mhz*1000)+"\n")
    for _ in range(20):
        actual=int(CAP.read_text())
        if actual == mhz*1000 or (actual < mhz*1000 and int(Path("/sys/class/thermal/cooling_device0/cur_state").read_text()) > 0):
            return
        time.sleep(.01)
    raise RuntimeError("CPU ceiling did not take effect")


def requested_limit():
    # Root-owned temporary ceilings are tied to the lifetime of the requesting helper.
    result = 1368
    for item in RUN.glob("limit-*"):
        try:
            pid = int(item.name.split("-")[1])
            if not Path(f"/proc/{pid}").exists():
                item.unlink(missing_ok=True)
                continue
            result = min(result,int(item.read_text()))
        except FileNotFoundError:
            continue
    return result


def serve():
    verify()
    cfg=load_policy()
    limit = cfg["idle_mhz"]
    ceiling(limit)
    prev = clocks()
    since = hot = None
    idle_since = last = time.monotonic()
    fault_until = 0
    external = 1368
    fault_id=0
    while True:
        now = time.monotonic()
        total, idle = clocks()
        busy = 1-(idle-prev[1])/max(1,total-prev[0])
        prev = total,idle
        if busy >= .15:
            idle_since = now
        try:
            c,g = sensors()
            mode,target,since,hot = govern(c,g,max(648,limit),now,since,hot,cfg)
        except (OSError,ValueError):
            c=g=None
            mode="invalid"
        if now-last > 2:
            mode="stale"
        last=now
        if mode in ("invalid","cutoff","stale"):
            if now>=fault_until: fault_id+=1
            fault_until=now+30
        if now < fault_until:
            if mode not in ("invalid","cutoff","stale"):
                mode="lockout"
            target=480
            since=hot=None
        elif now-idle_since >= 2 and mode in ("steady","hold","ramp"):
            # Never build up a full-speed launch while the board is idle.
            target=cfg["idle_mhz"] if max(c,g)<cfg["recover_c"] else min(cfg["idle_mhz"],target)
            mode="idle"
            since=None
        actual=int(CAP.read_text())//1000
        cooling=int(Path("/sys/class/thermal/cooling_device0/cur_state").read_text())
        if actual < limit and not cooling:
            external=min(external,actual)
        if actual > limit and actual >= external:
            external=1368
        target=min(target,requested_limit(),external)
        if target!=limit or actual>target:
            ceiling(target)
        limit=target
        row=dict(at=now,controller=os.getpid(),fault_id=fault_id,cpu=c,gpu=g,mode=mode,cap=limit,
                 mhz=int((BASE/"scaling_cur_freq").read_text())//1000,kernel=cooling)
        temp=RUN/"status.tmp"
        temp.write_text(json.dumps(row)+"\n")
        temp.replace(STATUS)
        time.sleep(.10)


def status():
    row=json.loads(STATUS.read_text())
    if not 0 <= time.monotonic()-row["at"] < 2:
        raise RuntimeError("Stale thermal service")
    if row["mode"] in ("cutoff","invalid","stale","lockout"):
        raise RuntimeError(f"Unsafe reading: {row}")
    return row


def request(mhz):
    if mhz not in STEPS:
        raise ValueError("Unsupported ceiling")
    status()
    path=RUN/f"limit-{os.getpid()}"
    tmp=path.with_suffix(".tmp")
    tmp.write_text(str(mhz))
    tmp.replace(path)
    try:
        for _ in range(25):
            time.sleep(.1)
            if status()["cap"]<=mhz and int(CAP.read_text())<=mhz*1000:
                print("ready",flush=True)
                sys.stdin.buffer.read()
                return
        raise RuntimeError("Thermal service failed to apply requested limit")
    finally:
        path.unlink(missing_ok=True)



def monitor():
    """Return a job-scoped reader. Detect faults even between two job polls."""
    initial=status()
    def read():
        row=status()
        if (row["controller"],row["fault_id"])!=(initial["controller"],initial["fault_id"]):
            raise RuntimeError("Controller restarted or tripped during job")
        return row
    return read


@contextmanager
def lease(mhz=None):
    """An optional upper bound. Never overrides a lower thermal or client request."""
    read=monitor()
    if not mhz:
        yield read
        return
    if mhz not in STEPS:
        raise ValueError("Invalid H5 frequency")
    cmd=["sudo","-n","/usr/local/sbin/bertha-thermal","limit",str(mhz)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            if proc.stdout.readline()!=b"ready\n" or read()["cap"]>mhz:
                raise RuntimeError("Clock request refused")
            yield read
        finally:
            proc.stdin.close()
            if proc.wait(timeout=6):
                raise RuntimeError("Clock helper failed")

def check():
    verify()
    cfg=load_policy()
    for _ in range(30):
        time.sleep(1)
        start=status()
        if start["mode"]=="idle" and max(start["cpu"],start["gpu"])<64:
            break
    if start["mode"]!="idle" or max(start["cpu"],start["gpu"])>=64:
        raise RuntimeError(f"Commission only after idle cooldown: {start}")
    # Fixed-duration integer workload. Each child has its own deadline.
    code="""import time
end=time.monotonic()+32
n=0
while time.monotonic()<end:
    if sum(range(10000))!=49995000: raise RuntimeError('arithmetic')
    n+=1
print(n)
"""
    read=monitor()
    rows=[]
    jobs=[]
    try:
        for _ in range(4):
            jobs.append(subprocess.Popen([sys.executable,"-I","-c",code],stdout=subprocess.PIPE,text=True))
        while any(p.poll() is None for p in jobs):
            rows.append(read())
            if time.monotonic()-start["at"]>38:
                raise RuntimeError("Test deadline")
            time.sleep(.15)
        counts=[int(p.stdout.read()) for p in jobs if p.returncode==0]
        if len(counts)!=4 or min(counts)<=0 or len(rows)<150:
            raise RuntimeError("Incomplete test")
    finally:
        for p in jobs:
            if p.poll() is None:p.kill()
        for p in jobs:p.wait()
    time.sleep(6)
    end=status()
    qualified=[f for f in STEPS if sum(r["mhz"]==f and max(r["cpu"],r["gpu"])<cfg["watch_c"] for r in rows)>=25]
    results=dict(best_short_mhz=max(qualified,default=None),board=os.uname().nodename,checks=sum(counts),samples=len(rows),
                 peak_c=max(r["cpu"] for r in rows),gpu_peak_c=max(r["gpu"] for r in rows),
                 median_mhz=statistics.median(r["mhz"] for r in rows),
                 highest_mhz=max(r["mhz"] for r in rows),cooldown_c=end["cpu"],end_cap=end["cap"])
    print(json.dumps(results),flush=True)
    if results["median_mhz"]<cfg["idle_mhz"] or results["peak_c"]>=cfg["slow_c"] or end["cap"]>cfg["idle_mhz"] or end["cpu"]>=cfg["recover_c"]:
        raise RuntimeError("Review cooling, competing jobs or clock limits before admission")


if __name__=="__main__":
    cmd=sys.argv[1]
    if cmd=="serve":serve()
    elif cmd=="policy":print(json.dumps(load_policy()))
    elif cmd=="check":check()
    elif cmd=="status":print(json.dumps(status()))
    elif cmd=="limit":request(int(sys.argv[2]))
    elif cmd=="verify":
        verify()
        load_policy(Path(sys.argv[2]) if len(sys.argv)>2 else CONFIG)
    elif cmd=="safe":
        verify()
        ceiling(480)
    else:raise SystemExit("Expected serve, check, status, verify, limit MHz or safe")
