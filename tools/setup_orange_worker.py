#!/usr/bin/env python3
"""Configure one fresh Orange Pi Prime from its local console after Armbian first login."""
import argparse
import os
from pathlib import Path
import re
import subprocess

MOUNT = "/media/bryan/shared"
ENTRY = ("10.0.0.2:/media/bryan/shared /media/bryan/shared nfs "
         "nofail,_netdev,noauto,x-systemd.automount,x-systemd.mount-timeout=10s,nolock 0 0")
PACKAGES = ["openssh-server", "nfs-common", "python3", "python3-venv"]
IMAGE = "26.11.0-trunk.137"
IMAGE_HOST = "SHA256:acqSDvyAOm4ZM8mjm+fMNFI5trgSuHwdnPO6PCwgFzE"


def plan(name, board, image, hostname, uid, gid, fingerprint, fstab):
    if not re.fullmatch(r"worker-[1-9][0-9]{0,3}", name):
        raise ValueError("use a unique worker-N name")
    if (board, image) != ("orangepiprime", IMAGE):
        raise ValueError("unexpected Armbian board or release")
    if hostname not in {"orangepiprime", name}:
        raise ValueError("refusing to rename a configured host")
    if (uid, gid) != (1000, 1000):
        raise ValueError("create bryan as the first regular account with UID/GID 1000")
    if not fingerprint.startswith("SHA256:") or fingerprint == IMAGE_HOST:
        raise ValueError("first boot has not established a fresh host identity")
    records = [line.split() for line in fstab.splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    matches = [row for row in records if len(row) > 1 and row[1] == MOUNT]
    if matches and matches != [ENTRY.split()]:
        raise ValueError("unexpected shared mount, inspect fstab before proceeding")
    return {"rename": hostname != name, "add_mount": not matches}


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def run(*args):
    subprocess.run(args, check=True)


def main():
    import pwd
    import socket
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--apply", action="store_true", help="apply at the new board console")
    args = parser.parse_args()
    release = dict(line.split("=", 1) for line in Path("/etc/armbian-release").read_text().splitlines()
                   if "=" in line and not line.startswith("#"))
    account = pwd.getpwnam("bryan")
    fstab = Path("/etc/fstab")
    host = output("ssh-keygen", "-lf", "/etc/ssh/ssh_host_ed25519_key.pub").split()[1]
    actions = plan(args.name, release["BOARD"], release["VERSION"], socket.gethostname(),
                   account.pw_uid, account.pw_gid, host, fstab.read_text())
    print("ED25519 host fingerprint", host)
    print("Machine identity SHA-256", output("sha256sum", "/etc/machine-id").split()[0])
    print("Planned actions", actions, "packages", PACKAGES)
    if not args.apply:
        return
    if os.geteuid() != 0 or not os.isatty(0) or os.environ.get("SSH_CONNECTION"):
        parser.error("apply requires root at the local console")
    if not re.fullmatch(r"[a-f0-9]{32}", Path("/etc/machine-id").read_text().strip()):
        parser.error("missing machine identity")
    if input("Confirm new board by typing its worker name: ") != args.name:
        parser.error("name mismatch")
    run("apt-get", "update")
    run("apt-get", "install", "-y", "--no-install-recommends", *PACKAGES)
    if actions["rename"]:
        run("hostnamectl", "set-hostname", args.name)
        hosts = Path("/etc/hosts")
        previous = hosts.read_text()
        updated = re.sub(r"(?m)^(127\.0\.1\.1[ \t]+)orangepiprime\b", r"\g<1>" + args.name, previous)
        if updated != previous:
            hosts.write_text(updated)
    Path(MOUNT).mkdir(parents=True, exist_ok=True)
    if actions["add_mount"]:
        with fstab.open("a") as stream:
            stream.write("\n" + ENTRY + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    run("systemctl", "daemon-reload")
    run("systemctl", "start", "media-bryan-shared.automount")
    run("systemctl", "enable", "--now", "ssh.service")
    probe = Path(MOUNT) / "tool-deployments/github-analyzer/b5813a2/src/repo_analyzer/swarm_worker.py"
    run("timeout", "20", "runuser", "-u", "bryan", "--", "test", "-r", str(probe))
    print("Shared worker code is readable. Check identity and controller access before admission.")


if __name__ == "__main__":
    main()
