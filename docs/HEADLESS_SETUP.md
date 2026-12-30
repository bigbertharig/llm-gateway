# Headless setup

Start with a Raspberry Pi Zero 2 W that already boots Raspberry Pi OS, connects
to Wi-Fi and accepts SSH. Gateway runs independently. No other Gateway, model
server, desktop session or Tailscale account is required. Internet access is
needed for cloud accounts. The Pi runs the controller while providers run the models.

**Trusted network only.** Anyone on the Pi's Wi-Fi subnet who can reach this
dashboard can operate it, including changing settings, using linked accounts
and accessing workspace files. HTTP leaves traffic, including API keys and
sign-in codes, unencrypted. Never forward this port from the internet. Use
the SSH option below before entering credentials on a shared network.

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
3. Open **Settings** at `/dashboard/cloud`. Connect one provider. Follow its
   device sign-in instructions or enter an API key and select a model.
4. Try a short message in **Chat**. Coding starts with an empty
   `/data/workspace`. Use one client at a time on a 512 MB Zero 2 W.
   Large sessions may exhaust memory. No existing account or workspace is imported.

The LAN service forwards dashboard routes and health checks to the unchanged
cloud-only Gateway on 127.0.0.1 port 18080. Host data lives under
`/opt/gateway-zero/data`. Keep that directory private. Both services restart
at boot. The runtime is separate from the Pi OS filesystem. Host CLI programs
and projects are not automatically visible inside it.

## More secure options

- Restrict TCP 18444 with a firewall to a trusted computer or isolated VLAN.
  This limits who can connect. HTTP traffic is still readable on the network.
- For encrypted, authenticated access, run
  `sudo systemctl disable --now gateway-lan` on the Pi, then run
  `ssh -N -L 127.0.0.1:18444:127.0.0.1:18080 USER@PI_IP` on your computer.
  Keep that session open and visit `http://127.0.0.1:18444/dashboard/coding`.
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
