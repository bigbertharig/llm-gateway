"""Read-only Orange Pi inventory. Compare software and flag shared identities."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
from datetime import datetime, timezone
from run_analyzer_swarm import parse_node
from llm_gateway.fleet_ssh import ssh_command

PROBE = r"""
import hashlib, json, os, platform, socket, subprocess
from pathlib import Path
def run(*args):
    return subprocess.run(args,text=True,capture_output=True,timeout=12).stdout.strip()
def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def release(path):
    return dict(line.split("=",1) for line in Path(path).read_text().splitlines()
                if "=" in line and not line.startswith("#"))
def fingerprint():
    return run("ssh-keygen","-lf","/etc/ssh/ssh_host_ed25519_key.pub").split()[1]
a=release("/etc/armbian-release")
packages=run("dpkg-query","-W","-f=${db:Status-Status}\\t${binary:Package}\\t${Version}\\n")
versions={}
for row in packages.splitlines():
    state,name,version=row.split("\t")
    if state=="installed":
        versions[name]=version
assert versions
path=Path(mount)/probe
enabled=run("systemctl","list-unit-files","--state=enabled","--no-legend","--no-pager")
print(json.dumps(dict(
    hostname=socket.gethostname(),board=a.get("BOARD"),image=a.get("VERSION"),
    version=release("/etc/os-release").get("DEBIAN_VERSION_FULL"),
    kernel=platform.release(),python=platform.python_version(),arch=platform.machine(),
    machine_id_sha256=digest("/etc/machine-id"),host_fingerprint=fingerprint(),
    uid=os.getuid(),gid=os.getgid(),user=run("id","-un"),packages=versions,
    enabled=sorted(row.split()[0] for row in enabled.splitlines() if row.strip()),
    failed=sorted(row.split()[0] for row in run("systemctl","--failed","--no-legend","--plain","--no-pager").splitlines() if row.strip()),
    network="dhcp" if "proto dhcp" in run("ip","route","show","default") else "other",
    shared=[line.split()[:4] for line in Path("/etc/fstab").read_text().splitlines()
            if len(line.split())>=4 and line.split()[1]==mount and not line.lstrip().startswith("#")],
    worker_sha256=digest(path) if path.is_file() else None,
    root_free_mib=os.statvfs("/").f_bavail*os.statvfs("/").f_frsize//1048576,
)))
"""

def collect(host, site):
    source = f"mount={site['mount']!r}\nprobe={site['probe']!r}\n" + PROBE
    command = ssh_command(host, shlex.join(["python3", "-B", "-c", source]))
    result = subprocess.run(command, capture_output=True, text=True, timeout=35)
    if result.returncode:
        raise RuntimeError(f"SSH or probe exit {result.returncode}")
    return json.loads(result.stdout)


def compare(observations):
    reference = min(observations)
    base = observations[reference]
    ignored = {"hostname","machine_id_sha256","host_fingerprint","packages","root_free_mib"}
    report = {}
    for node, info in observations.items():
        drift = [key for key in base if key not in ignored and base[key] != info.get(key)]
        packages = sorted(k for k in base["packages"].keys() | info["packages"].keys()
                          if base["packages"].get(k) != info["packages"].get(k))
        flags = []
        if info["hostname"] != node:
            flags.append("hostname_mismatch")
        for key in ("machine_id_sha256", "host_fingerprint"):
            if any(peer != node and data[key] == info[key] for peer, data in observations.items()):
                flags.append("duplicate_" + key)
        for key in ("worker_sha256", "shared", "enabled"):
            if not info.get(key):
                flags.append("missing_" + key)
        if info.get("failed"):
            flags.append("failed_units")
        report[node] = dict(differences=drift, package_changes=packages, flags=flags)
    return {"reference":reference, "comparison":report}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--node", action="append", type=parse_node, required=True)
    parser.add_argument("--out", type=Path, required=True)
    from setup_orange_worker import load_site
    parser.add_argument("--site", type=Path, help="private worker-site.json")
    args = parser.parse_args()
    site = load_site(args.site)
    if len(dict(args.node)) != len(args.node):
        parser.error("duplicate node")
    observations,errors={},{}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for node, future in [(node,pool.submit(collect,host,site)) for node,host in args.node]:
            try:
                observations[node]=future.result()
            except Exception as exc:
                errors[node]=str(exc)
    summary=compare(observations) if observations else {"comparison":{}}
    report=dict(summary, workers=observations, errors=errors, timestamp=datetime.now(timezone.utc).isoformat())
    temp=args.out.with_suffix(".tmp")
    temp.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    temp.replace(args.out)
    for node,row in sorted(summary["comparison"].items()):
        print(node,row["differences"],len(row["package_changes"]),row["flags"])
    if errors:
        print(errors)
    return int(bool(errors) or any(any(row.values()) for row in summary["comparison"].values()))


if __name__=="__main__":
    raise SystemExit(main())
