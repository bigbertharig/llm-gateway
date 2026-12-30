#!/bin/bash
set -eu
cd "$(dirname "$0")"
install -m 0644 tailscale_login.py /usr/local/lib/gateway-zero-login.py
cat >/etc/systemd/system/gateway-zero-login.socket <<'UNIT'
[Socket]
ListenStream=/opt/gateway-zero/app/login.sock
SocketGroup=gatewayzero
SocketMode=0660
Accept=yes
MaxConnections=6
RemoveOnStop=yes
[Install]
WantedBy=sockets.target
UNIT
cat >/etc/systemd/system/gateway-zero-login@.service <<'UNIT'
[Service]
ExecStart=/usr/bin/python3 -I /usr/local/lib/gateway-zero-login.py
StandardInput=socket
StandardOutput=socket
StandardError=null
RuntimeMaxSec=205
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/run
ProtectHome=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
UNIT
systemctl daemon-reload
systemctl enable gateway-zero-login.socket
if [[ ${1:-} != --next-boot ]]; then
    systemctl start gateway-zero-login.socket
fi
