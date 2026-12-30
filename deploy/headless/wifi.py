"""Convert the editable FAT file to a root-only NetworkManager profile."""

import hashlib
import os
import re
from pathlib import Path


def profile(text):
    fields = dict(
        line.split("=", 1)
        for line in text.splitlines()
        if line and not line.startswith("#")
    )
    country, ssid, password = (fields[k] for k in ("country", "ssid", "password"))
    if not re.fullmatch("[A-Z]{2}", country) or not 1 <= len(ssid.encode()) <= 32:
        raise ValueError("Check country and SSID")
    if not 8 <= len(password.encode()) <= 63:
        raise ValueError("Use an 8-63 byte WPA2 passphrase")
    key = hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()
    octets = "".join(f"{n};" for n in ssid.encode())
    return (
        country,
        f"""[connection]
id=Gateway WiFi
type=wifi
autoconnect=true
autoconnect-retries=0
[wifi]
mode=infrastructure
ssid={octets}
[wifi-security]
key-mgmt=wpa-psk
psk={key}
[ipv4]
method=auto
[ipv6]
method=auto
""",
    )


if __name__ == "__main__":
    os.umask(0o077)
    boot = Path("/boot/firmware")
    source = boot / "WIFI.txt"
    country, data = profile(source.read_text(encoding="utf-8-sig"))
    target = Path("/etc/NetworkManager/system-connections/gateway.nmconnection")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(data)
    target.chmod(0o600)
    cmd = boot / "cmdline.txt"
    args = [
        x
        for x in cmd.read_text().split()
        if not x.startswith("cfg80211.ieee80211_regdom=")
    ]
    cmd.write_text(" ".join(args + ["cfg80211.ieee80211_regdom=" + country]) + "\n")
    Path("/etc/default/crda").write_text("REGDOMAIN=" + country + "\n")
    source.unlink()
    (boot / "wpa_supplicant.conf").unlink(missing_ok=True)
