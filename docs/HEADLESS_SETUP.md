# Headless setup

This kit targets a Raspberry Pi Zero 2 W running Raspberry Pi OS. For other
Linux hosts, start with the [Linux setup options](GETTING_STARTED.md).
The kit assumes working Wi-Fi and SSH for the existing-host procedure.
Gateway can use cloud providers without a local model server or another Gateway.

**Replacing a device?** Follow the [host replacement checklist](PORTABILITY.md#replace-a-gateway-host).
The kit deploys a source archive under `/opt/gateway-zero/app`. Keep its
revision with your deployment notes and back up `/opt/gateway-zero/data`
privately. The first-install script refuses an existing service. On a small
board, check `free -h`, `vmstat 1 5` and service restart counts after startup
and during a request. The kit enables [lightweight mode](GETTING_STARTED.md#lightweight-mode).

**Trusted network only.** Anyone on the Pi's Wi-Fi subnet who can reach this
dashboard can operate it, including changing settings, using linked accounts
and accessing workspace files. HTTP leaves traffic, including API keys and
sign-in codes, unencrypted. Never forward this port from the internet. Use
the SSH option below before entering credentials on a shared network.

If the Pi already has Gateway, [secure and update the installation](GETTING_STARTED.md#secure-an-existing-gateway)
before adding accounts. A new owner should have independent keys and a private backup.

## Add Gateway to an accessible Pi

Use a 64-bit kernel, Raspberry Pi OS Lite Bookworm, Python 3, systemd, wlan0
and at least 2 GB free. The installer leaves your hostname, Wi-Fi, SSH and
existing login alone. It creates a dedicated system account and two services.
Ports 18080 and 18444 must be free. This is a first install, not an upgrade.

On a computer with Git, Python 3.11 or newer and internet access, run these
commands from the Gateway checkout. Use a clean build directory and a virtual
environment for build dependencies. Replace USER and PI_IP with your SSH details.

```sh
python -m pip install requests
python deploy/headless/build.py
scp -r kit USER@PI_IP:gateway-kit
ssh -t USER@PI_IP 'sudo bash gateway-kit/install.sh'
```

The builder packages committed Gateway source, an ARM64 Python runtime from
the official Python slim Bookworm image, pinned wheels and the official ARM64
Codex and Claude Code clients. Build for personal use under the clients' terms.
Docker is not required. Protect the kit like any installer run as root.
Checksums detect damage in transit. Only install a kit from a trusted source.

## First visit

1. Find the Pi's IPv4 address in the router's connected devices or use
   `hostname -I` on the Pi. Reserve its address in DHCP if desired.
2. Open `http://PI_IP:18444/dashboard/coding` from the same Wi-Fi subnet.
   Replace PI_IP. For example, `http://192.168.1.42:18444/dashboard/coding`.
3. Confirm the dashboard title, then [secure access](#more-secure-options).
   If you need the optional LAN-only Tailscale enrollment helper, use it on
   an isolated network before closing the LAN listener. Follow the
   [provider walkthrough](CLOUD_CONNECTORS.md#first-sign-in) over a protected session.
4. Try a short message in **Chat**. Coding starts with an empty
   `/data/workspace`. Use one client at a time on a 512 MB Zero 2 W.
   Large sessions may exhaust memory. No existing account or workspace is imported.

The LAN service forwards dashboard routes and health checks to the unchanged
cloud-only Gateway on 127.0.0.1 port 18080. Host data lives under
`/opt/gateway-zero/data`. Keep that directory private. Both services restart
at boot. The runtime is separate from the Pi OS filesystem. Host CLI programs
and projects are not automatically visible inside it.

## More secure options

For a single administrator, test a tunnel first. From the client computer run
the following command with your own SSH username and Pi address. Verify the
host key. The local port 18445 avoids a conflict with a desktop Gateway.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18445:127.0.0.1:18080 USER@PI_IP
```

Keep the terminal open. Check `http://127.0.0.1:18445/dashboard/cloud` and verify
the title. In a separate SSH session on the Pi, run the following commands
**only for the standard kit**. Custom installations can have different service
names. Keep the backend running.

```sh
sudo systemctl disable --now gateway-lan
systemctl is-active gateway-zero
systemctl is-enabled gateway-lan
```

Expect `active` and `disabled` respectively. The disabled check returns a
nonzero exit code. Confirm the tunnel still works and the former Wi-Fi URL
fails from another device. A firewall allowlist can limit temporary LAN access
but cannot encrypt HTTP. The SSH tunnel ends when you close its terminal.

- For multiple operators use an authenticated HTTPS deployment. Review
  [remote access](REMOTE_ACCESS_SECURITY.md) and the repository's
  `deploy/pi-lan-dashboard.nginx.conf.template` for client certificates.
  Disable the plaintext LAN service when replacing it.

## Optional first boot from a card

This path is only for an unbooted Pi OS Lite Bookworm card with the standard
firstboot command, userconf.txt, kernel8.img, no other boot automation and
about 420 MB free on bootfs. It was prepared for the 2024-11-19 image.
Complete the normal Pi user setup and enable SSH if desired before staging.
For an already configured Pi use the SSH procedure above.

Create `WIFI.txt` at the root of bootfs as UTF-8 plain text. Use a two-letter
country and a 2.4 GHz WPA2 network. Put the actual values after each equals
sign without quotes. Keep spaces that are part of the name or passphrase.

```text
country=US
ssid=Your network
password=Your passphrase
```

After building the kit run `python deploy/headless/stage.py D:/` with the
correct boot drive. Safely eject and power the Pi. Allow several minutes and
automatic reboots. Pi OS expands the filesystem. The hook selects the 64-bit
kernel, sets the hostname to gateway-zero and installs Gateway. NetworkManager
imports WIFI.txt and the importer removes the plaintext file and legacy
wpa_supplicant.conf after conversion. Conversion does not verify association.
To retry, recreate WIFI.txt and reboot. Try `http://gateway-zero.local:18444/dashboard/coding`
where mDNS works, or look up gateway-zero in the router.

## Troubleshooting

For a Zero 2 W, use a compatible 2.4 GHz network, the correct wireless country,
exact SSID and a reliable supply. A blinking LED alone cannot confirm Wi-Fi or
installation. Allow first boot and any automatic reboot to finish. Check DHCP
leases before interrupting power. A second manual boot is not a required step.
Use a clean shutdown before moving the card. A phone hotspot can isolate clients
even when it lists both devices. Recheck the address on the destination network.
The kit uses `wlan0` for its LAN checks even when Ethernet is plugged in.
See [connection checks](GETTING_STARTED.md#connection-checks) for phone DNS,
browser, firewall and Fleet issues. Keep logs private and redact sign-in links.

Check `gateway-install.log` on bootfs for the card method. Before first boot
only, restoring cmdline.pre-gateway and config.pre-gateway over their matching
.txt files cancels the hook. After boot use SSH to check the services.

```sh
systemctl status gateway-zero gateway-lan
journalctl -u gateway-zero -u gateway-lan -b --no-pager -n 80
curl http://127.0.0.1:18080/health
ip -4 addr show wlan0
```

A 403 can indicate a different subnet or an unexpected Host header. Use the
Pi's Wi-Fi IPv4 address. If the router isolates clients, use a trusted network
that allows communication. If setup failed after creating .installing, fix the
reported cause and rerun the installer from the same kit. Once working, archive
the kit off the boot partition to leave space for kernel updates. Maintain Pi OS
security updates and review the bundled runtime and clients separately.

## Optional Tailscale sign-in

Install Tailscale on the Pi host and start tailscaled separately. On a trusted
LAN, open Settings at `/dashboard/cloud`, choose **Log in to Tailscale**,
follow the sign-in link within three minutes, then select **Refresh**.
Anyone with access to this passwordless dashboard can initiate enrollment
while the Pi is signed out. Use an isolated network for initial setup.

The LAN proxy uses a restricted host helper over a local Unix socket.
It supports status and initial sign-in only. Enrollment blocks incoming
Tailscale connections and declines DNS and route changes. Remote dashboard
access requires separate setup. Never publish the passwordless LAN listener.
