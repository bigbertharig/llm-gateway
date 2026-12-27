"""Build a controller-specific Orange Pi Prime image without mounts or root privileges."""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from setup_orange_worker import load_site

BASE = "c54ec1faf5986f1ea31b03c2d26807444df08aa08135389219c4f6f75d0612e1"
OFFSET = 4194304
FILES = Path(__file__).with_name("orange_image")
DROP = ["/root/.not_logged_in_yet", "/etc/shadow-",
        "/etc/systemd/system/getty@.service.d/override.conf",
        "/etc/systemd/system/serial-getty@.service.d/override.conf"]
DROP += [f"/etc/ssh/ssh_host_{k}_key{suffix}" for k in ("rsa", "ecdsa", "ed25519")
         for suffix in ("", ".pub")]
SSH = """PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AuthenticationMethods publickey
PermitEmptyPasswords no
AllowUsers @ACCOUNT@
"""
PRE = """[Service]
ExecStartPre=
ExecStartPre=/usr/local/sbin/bertha-bootstrap
ExecStartPre=/usr/sbin/sshd -t
TimeoutStartSec=3min
"""


def public_key(data):
    lines = data.strip().splitlines()
    if len(lines) != 1 or lines[0].split()[:1] != ["ssh-ed25519"] or len(lines[0].split()) < 2:
        raise ValueError("expected a single Ed25519 public key")
    value = " ".join(lines[0].split()[:2]) + "\n"
    subprocess.run(["ssh-keygen", "-lf", "-"], input=value, text=True,
                   stdout=subprocess.DEVNULL, check=True)
    return value


def lock_root(data):
    rows = data.splitlines()
    if sum(r.startswith("root:") for r in rows) != 1:
        raise ValueError("unexpected root account")
    return "".join(("root:!:" + r.split(":", 2)[2] if r.startswith("root:") else r)
                   + "\n" for r in rows)


def debug(root, cmd):
    return subprocess.check_output(["/usr/sbin/debugfs", "-R", cmd, root],
                                   stderr=subprocess.DEVNULL, text=True)


def render(text, site):
    return (text.replace("@ACCOUNT@", site["account"]).replace("@UNIT@", site["unit"])
            .replace("@PROBE@", site["mount"] + "/" + site["probe"]))


def modify(root, key, site):
    def read(path):
        return debug(root, "cat " + path)
    conf = read("/etc/default/armbian-firstrun")
    if "OPENSSHD_REGENERATE_HOST_KEYS=true" not in conf:
        raise ValueError("unexpected firstrun settings")
    payload = {
        "/etc/shadow": (lock_root(read("/etc/shadow")), "0640", 42),
        "/etc/default/armbian-firstrun": (conf.replace("KEYS=true", "KEYS=false"), "0644", 0),
        "/etc/fstab": (read("/etc/fstab").rstrip() + "\n" + site["entry"] + "\n", "0644", 0),
        "/etc/bertha-controller.pub": (key, "0644", 0),
        "/etc/ssh/sshd_config.d/00-bertha.conf": (render(SSH, site), "0644", 0),
        "/etc/systemd/system/ssh.service.d/10-bertha.conf": (PRE, "0644", 0),
        "/etc/systemd/system/systemd-networkd-wait-online.service.d/zz-bertha.conf":
            ((FILES / "zz-bertha.conf").read_text(), "0644", 0),
        "/etc/systemd/system/bertha-deps.service":
            ((FILES / "bertha-deps.service").read_text(), "0644", 0),
    }
    payload["/usr/local/sbin/bertha-fleet-observer"] = (
        (FILES.parent / "fleet_cpu_probe.py").read_text(), "0755", 0)
    payload["/etc/systemd/system/bertha-fleet-observer.service"] = (
        (FILES / "bertha-fleet-observer.service").read_text(), "0644", 0)
    payload["/etc/bertha-thermal.json"] = ((FILES / "thermal-policy.json").read_text(), "0644", 0)
    payload["/usr/local/sbin/bertha-thermal"] = (
        (FILES.parent / "orange_thermal.py").read_text(), "0755", 0)
    payload["/etc/systemd/system/bertha-thermal.service"] = (
        (FILES / "bertha-thermal.service").read_text(), "0644", 0)
    if site.get("passwordless_sudo", False):
        payload["/etc/sudoers.d/90-bertha"] = (site["account"] + " ALL=(ALL:ALL) NOPASSWD: ALL\n", "0440", 0)
    for name in ("bertha-bootstrap", "bertha-deps"):
        subprocess.run(["bash", "-n", FILES / name], check=True)
        payload["/usr/local/sbin/" + name] = (render((FILES / name).read_text(), site), "0755", 0)
    cmds = ["rm " + path for path in DROP]
    cmds += ["set_inode_field /etc/sudoers.d/armbian-newt-colors mode 0100440",
             "mkdir /etc/systemd/system/ssh.service.d",
             "set_inode_field /etc/systemd/system/ssh.service.d uid 0",
             "set_inode_field /etc/systemd/system/ssh.service.d gid 0",
             "set_inode_field /etc/systemd/system/ssh.service.d mode 040755"]
    for i, (path, (value, mode, group)) in enumerate(payload.items()):
        src = Path(f"part{i}")
        src.write_text(value)
        if "sudoers.d" in path:
            subprocess.run(["/usr/sbin/visudo", "-cf", src], check=True)
        if path in ("/etc/shadow", "/etc/default/armbian-firstrun", "/etc/fstab"):
            cmds.append("rm " + path)
        cmds.extend([f"write {src} {path}", f"set_inode_field {path} mode 010{mode}",
                     f"set_inode_field {path} uid 0", f"set_inode_field {path} gid {group}"])
    link = "/etc/systemd/system/multi-user.target.wants/bertha-deps.service"
    cmds.append("symlink " + link + " ../bertha-deps.service")
    cmds.append("symlink /etc/systemd/system/multi-user.target.wants/bertha-fleet-observer.service ../bertha-fleet-observer.service")
    thermal_link = "/etc/systemd/system/multi-user.target.wants/bertha-thermal.service"
    cmds.append("symlink " + thermal_link + " ../bertha-thermal.service")
    proc = subprocess.run(["/usr/sbin/debugfs", "-w", "-f", "-", root],
                          text=True, input="\n".join(cmds) + "\n", capture_output=True, check=True)
    if proc.stderr.splitlines()[1:]:
        raise ValueError(proc.stderr[:500])
    for path, (value, mode, group) in payload.items():
        stat = debug(root, "stat " + path)
        fields = stat.split()
        if read(path) != value or fields[fields.index("Mode:")+1] != mode or (
                fields[fields.index("User:")+1] != "0" or fields[fields.index("Group:")+1] != str(group)):
            raise ValueError("incorrect payload or ownership " + path)
    if "Mode:  0440" not in debug(root, "stat /etc/sudoers.d/armbian-newt-colors"):
        raise ValueError("stock sudoers mode needs correction")
    for path in DROP:
        if debug(root, "stat " + path):
            raise ValueError("unexpected remaining file " + path)
    if "../bertha-thermal.service" not in debug(root, "stat " + thermal_link):
        raise ValueError("missing thermal service link")
    if read("/etc/machine-id") or "../bertha-deps.service" not in debug(root, "stat " + link):
        raise ValueError("image identity or unit mismatch")
    subprocess.run(["/usr/sbin/e2fsck", "-fn", root], check=True)


def build(base, keyfile, target, site_path=None):
    start = time.time()
    key = public_key(keyfile.read_text())
    if target.exists() or target.suffix != ".img":
        raise ValueError("choose a fresh .img output path")
    old = Path.cwd()
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        try:
            os.chdir(tmp)
            root = Path("root.ext4")
            print("Checking pinned image", flush=True)
            with lzma.open(base, "rb") as src, root.open("wb") as dest:
                prefix = src.read(OFFSET)
                h = hashlib.sha256(prefix)
                while block := src.read(2**20):
                    h.update(block)
                    dest.write(block)
            if h.hexdigest() != BASE:
                raise ValueError("wrong base image")
            print("Installing and validating first-boot files", flush=True)
            modify(root, key, load_site(site_path))
            with open("candidate", "wb") as dest, root.open("rb") as src:
                dest.write(prefix)
                shutil.copyfileobj(src, dest, 2**20)
                dest.flush()
                os.fsync(dest.fileno())
            with open("candidate", "rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            os.link("candidate", target)
            print(json.dumps(dict(base=BASE, image=target.name, bytes=target.stat().st_size,
                                  sha256=digest, started=start, finished=time.time())), flush=True)
        finally:
            os.chdir(old)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "public_key", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--site", type=Path, help="private worker-site.json")
    args = parser.parse_args()
    build(args.base.resolve(), args.public_key.resolve(), args.output.absolute(), args.site.resolve() if args.site else None)
