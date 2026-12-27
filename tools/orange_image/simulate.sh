#!/bin/bash
# Run against an extracted candidate on an ARM64 controller, without host mounts or LAN.
set -euo pipefail
root=$(realpath "$1")
test -x "$root/usr/local/sbin/bertha-bootstrap"
systemd-analyze verify --root="$root" ssh.service bertha-deps.service bertha-thermal.service
for i in $(seq 1 "${2:-1}"); do
  bwrap --unshare-all --die-with-parent --uid 0 --gid 0 --ro-bind "$root" / \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --tmpfs /home --tmpfs /var/lib \
    --ro-bind "$root/etc" /mnt --tmpfs /etc /bin/bash -seu <<'SIM'
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
set -o pipefail
umask 022
cp -a --no-preserve=ownership /mnt/. /etc/
mkdir -m 0755 /run/sshd
test ! -s /etc/machine-id
test ! -e /etc/ssh/ssh_host_ed25519_key
test ! -e /root/.not_logged_in_yet
test ! -e /etc/systemd/system/getty@.service.d/override.conf
test ! -e /etc/systemd/system/serial-getty@.service.d/override.conf
grep -q '^root:!:' /etc/shadow
grep -q '^OPENSSHD_REGENERATE_HOST_KEYS=false$' /etc/default/armbian-firstrun
chmod u+w /etc/machine-id
tr -d '-' </proc/sys/kernel/random/uuid > /etc/machine-id
account=$(awk '$1=="AllowUsers" {print $2}' /etc/ssh/sshd_config.d/00-bertha.conf)
[[ $account =~ ^[a-z][a-z0-9_]{0,30}$ && $account != root ]]
# Single-UID namespace. Model account databases and skip chown, kernel
# hostname and system sync. Only generate the Ed25519 key for these trials.
groupadd() { echo "${account}:x:1000:" >> /etc/group; }
useradd() {
  echo "${account}:x:1000:1000::/home/${account}:/bin/bash" >> /etc/passwd
  echo "${account}:!:20000:0:99999:7:::" >> /etc/shadow
  mkdir -p /home/${account}
}
passwd() { [[ $* == "-l ${account}" ]]; }
install() {
  local opts=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o|-g) shift 2 ;;
      *) opts+=("$1"); shift ;;
    esac
  done
  command install "${opts[@]}"
}
hostname() { [[ $1 == prime-* ]]; }
sync() { :; }
ssh-keygen() {
  if [[ $1 == -A ]]; then
    command ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/ssh_host_ed25519_key
  else
    command ssh-keygen "$@"
  fi
}
# Source in subshells to exercise the stamp on a second invocation.
( source /usr/local/sbin/bertha-bootstrap ) >/dev/null
test -e /var/lib/bertha-enrolled
( source /usr/local/sbin/bertha-bootstrap ) >/dev/null
cmp /etc/bertha-controller.pub /home/${account}/.ssh/authorized_keys
test "$(stat -c %a /home/${account}/.ssh/authorized_keys)" = 600
test "$(cat /etc/hostname)" = "prime-$(cut -c1-12 /etc/machine-id)"
sshd -t
sshd -T >/tmp/effective
for rule in "passwordauthentication no" "permitrootlogin no" "authenticationmethods publickey" "allowusers ${account}" "pubkeyauthentication yes"; do
  grep -Fxq "$rule" /tmp/effective
done
echo "$(cat /etc/hostname) $(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f2)"
SIM
done | awk -v count="${2:-1}" '
  NF != 2 || names[$1]++ || keys[$2]++ { failed=1 }
  END { if (failed || NR != count) exit 1; print NR, "unique simulated identities and repeat starts passed" }'
