#!/usr/bin/env python3
"""Configure one fresh Orange Pi Prime after Armbian first login."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

def load_site(path=None):
    path = path or Path.home()/".config/llm-gateway/worker-site.json"
    site = json.loads(path.read_text())
    user = site["account"]
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", user) or user == "root":
        raise ValueError("invalid worker account")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*:/(?:[a-zA-Z0-9_.-]+/)*[a-zA-Z0-9_.-]+", site["export"]):
        raise ValueError("expected host:/absolute/export")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", site["probe"]):
        raise ValueError("invalid relative probe")
    if any(x in (".", "..") for key in ("export", "probe") for x in site[key].split("/")):
        raise ValueError("invalid path component")
    if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", site["image_host"]):
        raise ValueError("supply the stock image fingerprint")
    if type(site.get("passwordless_sudo", False)) is not bool:
        raise ValueError("passwordless_sudo must be boolean")
    mount = f"/media/{user}/shared"
    return dict(site, mount=mount, unit=f"media-{user}-shared.automount",
                entry=f"{site['export']} {mount} nfs "
                      "nofail,_netdev,noauto,x-systemd.automount,x-systemd.mount-timeout=10s,nolock 0 0")


PACKAGES = ["openssh-server", "nfs-common", "python3", "python3-venv"]
IMAGE = "26.11.0-trunk.137"


def plan(name, board, image, hostname, uid, gid, fingerprint, fstab, site):
    if not re.fullmatch(r"worker-[1-9][0-9]{0,3}", name):
        raise ValueError("use a unique worker-N name")
    if (board, image) != ("orangepiprime", IMAGE):
        raise ValueError("unexpected Armbian board or release")
    if hostname not in {"orangepiprime", name}:
        raise ValueError("refusing to rename a configured host")
    if (uid, gid) != (1000, 1000):
        raise ValueError("create the configured worker user as the first regular account with UID/GID 1000")
    if not fingerprint.startswith("SHA256:") or fingerprint == site["image_host"]:
        raise ValueError("first boot has not established a fresh host identity")
    records = [line.split() for line in fstab.splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    matches = [row for row in records if len(row) > 1 and row[1] == site["mount"]]
    if matches and matches != [site["entry"].split()]:
        raise ValueError("unexpected shared mount, inspect fstab before proceeding")
    return {"rename": hostname != name, "add_mount": not matches}


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def run(*args):
    subprocess.run(args, check=True)


def validate_apply(uid, interactive, remote, expected, actual):
    if uid != 0 or not interactive:
        raise ValueError("apply requires an interactive root terminal")
    if remote and not expected:
        raise ValueError("SSH setup requires --expected-host-key")
    if expected is not None and expected != actual:
        raise ValueError("worker fingerprint does not match the expected host key")


def main():
    import pwd
    import socket
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--apply", action="store_true", help="apply interactively on the new board")
    parser.add_argument("--expected-host-key", help="pinned ED25519 SHA256 fingerprint for SSH setup")
    parser.add_argument("--site", type=Path, help="private worker-site.json")
    args = parser.parse_args()
    site = load_site(args.site)
    release = dict(line.split("=", 1) for line in Path("/etc/armbian-release").read_text().splitlines()
                   if "=" in line and not line.startswith("#"))
    account = pwd.getpwnam(site["account"])
    fstab = Path("/etc/fstab")
    host = output("ssh-keygen", "-lf", "/etc/ssh/ssh_host_ed25519_key.pub").split()[1]
    actions = plan(args.name, release["BOARD"], release["VERSION"], socket.gethostname(),
                   account.pw_uid, account.pw_gid, host, fstab.read_text(), site)
    print("ED25519 host fingerprint", host)
    print("Machine identity SHA-256", output("sha256sum", "/etc/machine-id").split()[0])
    print("Planned actions", actions, "packages", PACKAGES)
    tools = Path(__file__).resolve().parent
    thermal = tools / "orange_thermal.py"
    unit = tools / "orange_image" / "bertha-thermal.service"
    policy = unit.with_name("thermal-policy.json")
    print("Thermal controller and 32-second four-core commissioning test planned")
    if not args.apply:
        return
    try:
        remote = any(os.environ.get(k) for k in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))
        # sudo can filter the SSH environment and allocate a fresh pseudo-terminal.
        if os.isatty(0) and os.ttyname(0).startswith("/dev/pts/"):
            remote = True
        validate_apply(os.geteuid(), os.isatty(0), remote, args.expected_host_key, host)
    except ValueError as exc:
        parser.error(str(exc))
    if not re.fullmatch(r"[a-f0-9]{32}", Path("/etc/machine-id").read_text().strip()):
        parser.error("missing machine identity")
    if input("Confirm new board by typing its worker name: ") != args.name:
        parser.error("name mismatch")
    if not unit.is_file() or not thermal.is_file():
        parser.error("copy the complete tools directory, including orange_image")
    run("/usr/bin/python3", "-I", str(thermal), "verify", str(policy))
    run("apt-get", "update")
    run("apt-get", "install", "-y", "--no-install-recommends", *PACKAGES)
    if actions["rename"]:
        run("hostnamectl", "set-hostname", args.name)
        hosts = Path("/etc/hosts")
        previous = hosts.read_text()
        updated = re.sub(r"(?m)^(127\.0\.1\.1[ \t]+)orangepiprime\b", r"\g<1>" + args.name, previous)
        if updated != previous:
            hosts.write_text(updated)
    Path(site["mount"]).mkdir(parents=True, exist_ok=True)
    if actions["add_mount"]:
        with fstab.open("a") as stream:
            stream.write("\n" + site["entry"] + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    run("install", "-m", "0644", str(policy), "/etc/bertha-thermal.json")
    run("install", "-m", "0755", str(thermal), "/usr/local/sbin/bertha-thermal")
    run("install", "-m", "0644", str(unit), "/etc/systemd/system/bertha-thermal.service")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", site["unit"])
    run("systemctl", "enable", "--now", "ssh.service")
    probe = Path(site["mount"]) / site["probe"]
    run("timeout", "20", "runuser", "-u", site["account"], "--", "test", "-r", str(probe))
    run("systemctl", "enable", "bertha-thermal.service")
    run("systemctl", "restart", "bertha-thermal.service")
    report = output("timeout", "90", "runuser", "-u", site["account"], "--",
                    "/usr/bin/python3", "-I", "/usr/local/sbin/bertha-thermal", "check")
    Path("/var/lib/bertha-thermal-check.json").write_text(report + "\n")
    print(report)
    print("Shared worker code is readable. Check identity and controller access before admission.")


if __name__ == "__main__":
    main()
