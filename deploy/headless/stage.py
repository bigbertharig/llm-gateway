"""Stage a verified kit on a fresh Pi OS Lite Bookworm boot partition."""

import argparse
import hashlib
import shutil
from pathlib import Path


def verify(kit):
    for line in (kit / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        with (kit / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"Bad checksum for {name}")


def stage(boot, kit):
    cmd = boot / "cmdline.txt"
    config = boot / "config.txt"
    original = cmd.read_text().strip()
    if (
        "init=/usr/lib/raspberrypi-sys-mods/firstboot" not in original
        or "systemd." in original
        or not (boot / "kernel8.img").is_file()
        or not (boot / "bcm2710-rpi-zero-2-w.dtb").is_file()
        or not (boot / "userconf.txt").is_file()
    ):
        raise ValueError(
            "Expected first-boot Pi OS Lite with userconf.txt and no other boot automation"
        )
    for name in (
        "gateway-first.sh",
        "gateway-kit",
        "cmdline.pre-gateway",
        "config.pre-gateway",
    ):
        if (boot / name).exists():
            raise FileExistsError(name)
    if not (boot / "WIFI.txt").exists():
        raise ValueError("Create WIFI.txt on the boot volume first")
    verify(kit)
    size = sum(p.stat().st_size for p in kit.rglob("*") if p.is_file())
    if shutil.disk_usage(boot).free < size + 12 * 1024**2:
        raise ValueError("Insufficient boot space")
    shutil.copyfile(cmd, boot / "cmdline.pre-gateway")
    shutil.copyfile(config, boot / "config.pre-gateway")
    dest = boot / "gateway-kit"
    shutil.copytree(kit, dest, copy_function=shutil.copyfile)
    verify(dest)
    shutil.copyfile(dest / "gateway-first.sh", boot / "gateway-first.sh")
    with config.open("a", newline="\n") as out:
        out.write("\n[all]\narm_64bit=1\n")
    cmd.write_text(
        original + " systemd.run=/boot/firmware/gateway-first.sh"
        " systemd.run_success_action=reboot systemd.unit=kernel-command-line.target\n",
        newline="\n",
    )
    print("Verified kit and staged first boot")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--kit", type=Path, default=Path("kit"))
    args = parser.parse_args()
    stage(args.boot, args.kit)
