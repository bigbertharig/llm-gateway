#!/usr/bin/env python3
"""Manage Orange Pi Prime workers over pinned SSH. Use status, policy, install, check or bench."""
import argparse
import os
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
import io
from orange_thermal import load_policy

HERE=Path(__file__).resolve().parent
POLICY=HERE/"orange_image/thermal-policy.json"
FILES=[HERE/"orange_thermal.py", POLICY, HERE/"orange_image/bertha-thermal.service"]
TOOL="/usr/local/sbin/bertha-thermal"
INSTALL="""
set -eu
test "$(tr -d '\\000' </proc/device-tree/model)" = 'Xunlong Orange Pi Prime'
test "$(cat /sys/devices/system/cpu/cpufreq/policy0/scaling_governor)" = ondemand
if pgrep -x coremark >/dev/null; then echo 'CoreMark busy' >&2; exit 1; fi
d=$(mktemp -d)
trap 'rm -f "$d/orange_thermal.py" "$d/thermal-policy.json" "$d/bertha-thermal.service"; rmdir "$d"' EXIT
tar -xf - -C "$d"
cd "$d"
python3 -I orange_thermal.py verify thermal-policy.json
if systemctl is-active --quiet bertha-thermal && test -e /etc/bertha-thermal.json; then
  python3 -I /usr/local/sbin/bertha-thermal status >/dev/null
  for n in 1 2 3 4 5 6 7 8 9 10; do
    grep -q '"mode": "idle"' /run/bertha-thermal/status.json && break
    sleep 1
  done
  grep -q '"mode": "idle"' /run/bertha-thermal/status.json || { echo "worker busy" >&2; exit 1; }
fi
sudo -n install -m 0644 thermal-policy.json /etc/bertha-thermal.json
sudo -n install -m 0755 orange_thermal.py /usr/local/sbin/bertha-thermal
sudo -n install -m 0644 bertha-thermal.service /etc/systemd/system/bertha-thermal.service
sudo -n systemd-analyze verify bertha-thermal.service
sudo -n systemctl daemon-reload
sudo -n systemctl enable --quiet bertha-thermal.service
sudo -n systemctl restart bertha-thermal.service
sleep 5
systemctl is-enabled --quiet bertha-thermal
systemctl is-active --quiet bertha-thermal
test "$(systemctl show -p NRestarts --value bertha-thermal)" = 0
python3 -I /usr/local/sbin/bertha-thermal status
"""

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["status","install","check","policy","bench"])
    parser.add_argument("workers",nargs="+",type=int,help="Worker numbers or a space-separated list")
    parser.add_argument("--output",type=Path,help="New JSONL path for bench samples")
    parser.add_argument("--seconds",type=int,default=60,help="CoreMark duration for bench (20-900 seconds)")
    parser.add_argument("--prefix",default=os.getenv("CPU_WORKER_PREFIX", "10.0.0"))
    args=parser.parse_args()
    import ipaddress
    ipaddress.IPv4Address(args.prefix+".1")
    if len(set(args.workers))!=len(args.workers) or any(not 1<=n<=254 for n in args.workers):
        parser.error("Use distinct final IPv4 octets")
    cfg=load_policy(POLICY)
    if args.action!="bench" and args.output:parser.error("--output requires bench")
    if args.action=="bench":
        if min(args.workers)<10 or not 20<=args.seconds<=900:
            parser.error("CoreMark uses worker numbers 10-254 and 20-900 seconds")
        script=Path.home()/"benchmarking/scripts/integration/linpack/thermal_ramp.py"
        if not script.is_file():
            parser.error("Install the companion Benchmarking checkout on the controller")
        stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output=args.output or Path.home()/"linpack"/"results"/f"thermal-{stamp}.jsonl"
        output.parent.mkdir(parents=True,exist_ok=True)
        cmd=[sys.executable,str(script),str(args.seconds),*map(str,args.workers)]
        with output.open("x") as log:
            print(f"Samples: {output}",flush=True)
            proc=subprocess.run(cmd,stdout=log,env=dict(os.environ, CPU_WORKER_PREFIX=args.prefix))
        passed=set()
        for line in output.read_text().splitlines():
            row=json.loads(line)
            if row["phase"]!="result":
                continue
            ok=(row["status"]=="complete" and row["seconds"]>=args.seconds and
                row["completed_iterations"]>0 and len({b[1] for b in row["batches"]})==4)
            if ok:
                passed.add(row["node"])
            print(json.dumps(dict(worker=row["node"],accepted=ok,status=row["status"],
                                  seconds=row["seconds"],peak_c=row["peak"],
                                  median_mhz=row["median_mhz"],samples=len(row["samples"]),
                                  validated_batches=len(row["batches"]),
                                  iterations=row["completed_iterations"])))
        failed=set(args.workers)-passed
        if failed:
            print("Review workers:",sorted(failed),file=sys.stderr)
        return int(bool(proc.returncode or failed))
    data=b""
    if args.action=="install":
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode="w") as archive:
            for p in FILES:archive.add(p,arcname=p.name)
        data=stream.getvalue()
    def one(n):
        command=f'test "$(hostname)" = worker-{n} || exit 42\n'
        if args.action=="install":
            command+=INSTALL
        else:
            command+=f"systemctl is-enabled --quiet bertha-thermal && systemctl is-active --quiet bertha-thermal && {TOOL} {args.action}"
        try:
            r=subprocess.run(["ssh","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes",
                              "-o","UpdateHostKeys=no","-o","ConnectTimeout=6",f"{args.prefix}.{n}",command],
                             input=data,capture_output=True,timeout=105)
            if r.returncode:
                raise RuntimeError(f"SSH exit {r.returncode}: {r.stderr.decode()[-300:]}")
            row=json.loads(r.stdout)
            if args.action=="policy" and row!=cfg:raise RuntimeError("policy drift")
            print(json.dumps({"worker":n,**row}),flush=True)
            return True
        except Exception as exc:
            print(f"worker-{n}: {exc}",file=sys.stderr,flush=True)
            return False
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return int(not all(list(pool.map(one,args.workers))))

if __name__=="__main__":
    sys.exit(main())
