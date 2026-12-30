#!/bin/bash
set -Eeuo pipefail
cd "$(dirname "$0")"
R=/opt/gateway-zero
test "$EUID" = 0 || { echo "Use sudo bash install.sh"; exit 1; }
sha256sum --quiet -c SHA256SUMS
if [[ ! -e "$R/.installing" ]]; then
    for unit in gateway-zero gateway-lan; do
        if systemctl cat "$unit.service" >/dev/null 2>&1; then echo "Existing $unit service"; exit 1; fi
    done
    if id gatewayzero >/dev/null 2>&1; then echo "Account gatewayzero exists"; exit 1; fi
    if ss -H -ltn '( sport = :18080 or sport = :18444 )' | grep -q .; then echo "Ports in use"; exit 1; fi
    mkdir "$R"
    touch "$R/.installing"
fi
for archive in layer*.tar.gz; do tar -xzf "$archive" -C "$R"; done
mkdir -p "$R/app" "$R/data"
tar -xzf gateway.tar.gz -C "$R/app"
cp lan.py "$R/app/"
python3 - "$R" <<'PY'
import sys, zipfile
from pathlib import Path
root = Path(sys.argv[1])
for wheel in Path("wheels").glob("*.whl"):
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(root / "usr/local/lib/python3.11/site-packages")
PY
chroot "$R" /usr/local/bin/python3 -c 'import fastapi, httpx, uvicorn, PIL.Image, pypdfium2, zeroconf'
id gatewayzero >/dev/null 2>&1 || useradd --system --user-group --home-dir /data --shell /usr/sbin/nologin gatewayzero
chown gatewayzero:gatewayzero "$R/data"
chmod 700 "$R/data"
getent passwd gatewayzero >> "$R/etc/passwd"
getent group gatewayzero >> "$R/etc/group"
touch "$R/etc/resolv.conf"

mkdir -p "$R/opt/codex" "$R/opt/claude"
tar --strip-components=3 -xzf codex.tgz -C "$R/opt/codex" package/vendor/aarch64-unknown-linux-musl
tar --strip-components=1 -xzf claude.tgz -C "$R/opt/claude"
ln -sf /opt/codex/bin/codex "$R/usr/local/bin/codex"
ln -sf /opt/codex/codex-path/rg "$R/usr/local/bin/rg"
ln -sf /opt/claude/claude "$R/usr/local/bin/claude"
install -d -m 700 -o gatewayzero -g gatewayzero "$R/data/workspace"
for name in gateway-zero gateway-lan; do
    run='-m llm_gateway'
    if [[ $name == gateway-lan ]]; then
        run='-m uvicorn lan:app --host 0.0.0.0 --port 18444 --no-proxy-headers --no-access-log'
    fi
    cat >"/etc/systemd/system/$name.service" <<UNIT
[Unit]
Description=$name
After=network.target
[Service]
User=gatewayzero
Group=gatewayzero
RootDirectory=$R
MountAPIVFS=yes
BindReadOnlyPaths=/etc/resolv.conf
WorkingDirectory=/data
Environment=PATH=/usr/local/bin:/usr/bin:/bin HOME=/data PYTHONPATH=/app/src:/app GATEWAY_MODE=cloud GATEWAY_PORT=18080 GATEWAY_BIND=127.0.0.1
Environment=CHAT_DATA_ROOT=/data/chat CLOUD_SETTINGS_ROOT=/data/cloud DASHBOARD_TRANSFER_ROOT=/data/transfers
Environment=CODEX_CHAT_WORKSPACES=/data/workspace CODEX_CHAT_RESEARCH_ROOT=/data/research
Environment=PYTHONDONTWRITEBYTECODE=1 GATEWAY_RESTART_ENABLED=0 GATEWAY_LIGHTWEIGHT=1 GATEWAY_CODEX_API_FILE_AUTH=1
ExecStart=/usr/local/bin/python3 $run
Restart=always
RestartSec=8
NoNewPrivileges=yes
UMask=0077
[Install]
WantedBy=multi-user.target
UNIT
done
bash install-login.sh "${1:-}"
systemctl daemon-reload
systemctl enable gateway-zero.service gateway-lan.service
if [[ ${1:-} != --next-boot ]]; then
    systemctl start gateway-zero.service gateway-lan.service
fi
rm "$R/.installing"
