#!/bin/bash
set -Eeuo pipefail
B=/boot/firmware
cd "$B/gateway-kit"
exec >>"$B/gateway-install.log" 2>&1
trap 'echo "Install failed at line $LINENO. See docs/HEADLESS_SETUP.md"; sync' ERR
sha256sum --quiet -c SHA256SUMS
echo gateway-zero > /etc/hostname
sed -i -E 's/^127\.0\.1\.1.*/127.0.1.1 gateway-zero/' /etc/hosts
install -m 755 wifi.py /usr/local/sbin/gateway-wifi.py
cat >/etc/systemd/system/gateway-wifi.service <<'UNIT'
[Unit]
Description=Import Gateway Wi-Fi settings
After=local-fs.target systemd-rfkill.service
Before=NetworkManager.service
RequiresMountsFor=/boot/firmware
[Service]
Type=oneshot
ExecStart=/bin/bash -c 'if test -f /boot/firmware/WIFI.txt; then /usr/bin/python3 /usr/local/sbin/gateway-wifi.py >>/boot/firmware/gateway-install.log 2>&1; fi'
ExecStart=-/usr/sbin/rfkill unblock wifi
[Install]
WantedBy=multi-user.target
UNIT
systemctl enable gateway-wifi.service
if [[ -f "$B/WIFI.txt" ]]; then
    python3 wifi.py || echo "Check WIFI.txt and reboot to retry."
fi
rfkill unblock wifi || true
sed -i -E 's@ systemd.run=/boot/firmware/gateway-first.sh@@g; s/ systemd.run_success_action=reboot//g; s/ systemd.unit=kernel-command-line.target//g' "$B/cmdline.txt"
sync
if bash install.sh --next-boot; then
    echo "Install complete. Rebooting into Gateway."
else
    echo "Gateway install failed. Retry sudo bash /boot/firmware/gateway-kit/install.sh after reboot."
fi
sync
