#!/usr/bin/env bash
# Boot the lab VM in the background and wait for SSH and cloud-init.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_cmd qemu-system-aarch64
[[ -f "$LAB_DISK" ]] || fail "run lab/vm/prepare.sh first"
efi=/opt/homebrew/share/qemu/edk2-aarch64-code.fd
[[ -f "$efi" ]] || fail "missing $efi (brew install qemu)"

if [[ -f "$LAB_PID" ]] && kill -0 "$(cat "$LAB_PID")" 2>/dev/null; then
  echo "lab VM already running"
else
  # User-mode networking; only SSH is forwarded, bound to the host loopback.
  qemu-system-aarch64 \
    -machine virt,accel=hvf -cpu host -m "$VM_MEMORY_MIB" -smp "$VM_CPUS" \
    -bios "$efi" -display none -daemonize -pidfile "$LAB_PID" \
    -serial "file:$LAB_LOG" \
    -drive "file=$LAB_DISK,if=virtio,format=qcow2,discard=unmap,detect-zeroes=unmap" \
    -drive "file=$LAB_SEED,if=virtio,media=cdrom,format=raw" \
    -netdev "user,id=net0,hostfwd=tcp:127.0.0.1:$VM_SSH_PORT-:22" \
    -device virtio-net-pci,netdev=net0
fi

for _ in $(seq 1 120); do
  lab_ssh true 2>/dev/null && break
  sleep 3
done
lab_ssh true || fail "SSH did not come up; see $LAB_LOG"
lab_ssh 'cloud-init status --wait >/dev/null; cloud-init status'
