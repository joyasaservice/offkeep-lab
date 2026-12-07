# shellcheck shell=bash
# Shared paths for the lab VM helpers. Source, do not execute.
set -euo pipefail
LAB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LAB_VM_DIR="$LAB_ROOT/lab/vm"
LAB_STATE="$LAB_ROOT/lab/state/vm"
# shellcheck source=pins.env
source "$LAB_VM_DIR/pins.env"
LAB_DISK="$LAB_STATE/lab.qcow2"
LAB_SEED="$LAB_STATE/seed.iso"
LAB_KEY="$LAB_STATE/id_ed25519"
LAB_PID="$LAB_STATE/qemu.pid"
LAB_LOG="$LAB_STATE/serial.log"
LAB_USER=lab
LAB_GUEST_REPO=/home/lab/offkeep-lab

fail() { echo "error: $*" >&2; exit 1; }
require_cmd() { command -v "$1" >/dev/null 2>&1 || fail "missing command: $1"; }

lab_ssh() {
  ssh -i "$LAB_KEY" -p "$VM_SSH_PORT" \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    -o ConnectTimeout=5 -o ServerAliveInterval=30 \
    "$LAB_USER@127.0.0.1" "$@"
}
