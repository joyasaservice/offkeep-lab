#!/usr/bin/env bash
# Create a disposable Debian ARM64 lab VM disk and cloud-init seed. Needs WAN (connected preparation).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_cmd qemu-img; require_cmd curl; require_cmd shasum; require_cmd ssh-keygen; require_cmd hdiutil

mkdir -p "$LAB_STATE/cache" "$LAB_STATE/seed"
base="$LAB_STATE/cache/$(basename "$DEBIAN_IMAGE_URL")"
if [[ ! -f "$base" ]]; then
  curl -fL --retry 3 "$DEBIAN_IMAGE_URL" -o "$base.tmp"
  mv "$base.tmp" "$base"
fi
echo "$DEBIAN_IMAGE_SHA512  $base" | shasum -a 512 -c - >/dev/null || fail "checksum mismatch: $base"

[[ -f "$LAB_KEY" ]] || ssh-keygen -q -t ed25519 -N '' -C offkeep-lab -f "$LAB_KEY"

rm -f "$LAB_DISK"
qemu-img create -q -f qcow2 -F qcow2 -b "$base" "$LAB_DISK"
qemu-img resize -q "$LAB_DISK" "$VM_DISK_SIZE"

cat > "$LAB_STATE/seed/meta-data" <<META
instance-id: offkeep-lab-$(date -u +%Y%m%d%H%M%S)
local-hostname: offkeep-lab
META
cat > "$LAB_STATE/seed/user-data" <<USER
#cloud-config
hostname: offkeep-lab
ssh_pwauth: false
users:
  - name: $LAB_USER
    shell: /bin/bash
    groups: [adm, sudo, users]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
    ssh_authorized_keys:
      - $(cat "$LAB_KEY.pub")
package_update: true
packages: [docker.io, docker-compose, nftables, rsync, curl, ca-certificates, python3, jq, bind9-dnsutils, conntrack]
write_files:
  - path: /etc/offkeep-lab-vm
    content: "disposable offkeep-lab VM; experimental firewall changes are permitted here\n"
runcmd:
  - [usermod, -aG, docker, $LAB_USER]
  - [systemctl, enable, --now, docker]
USER
rm -f "$LAB_SEED"
hdiutil makehybrid -iso -joliet -default-volume-name cidata -o "$LAB_SEED" "$LAB_STATE/seed" >/dev/null
echo "prepared $LAB_DISK"
