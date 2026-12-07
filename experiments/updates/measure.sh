#!/usr/bin/env bash
# Install one update package in the lab VM, under a cgroup memory ceiling with swap disabled.
# The install runs in a network namespace that has only the loopback interface.
#   measure.sh PYTHON STORE PACKAGE EVIDENCE TRUSTED_PIN READER MEMORY_MAX_BYTES
set -euo pipefail
[[ -f /etc/offkeep-lab-vm ]] || { echo 'Run this in the disposable lab VM' >&2; exit 1; }
[[ $# == 7 ]] || { echo 'Usage: measure.sh PYTHON STORE PACKAGE EVIDENCE TRUSTED_PIN READER MEMORY_MAX' >&2; exit 1; }
[[ "$7" =~ ^[1-9][0-9]*$ ]] || { echo 'MEMORY_MAX must be a count of bytes' >&2; exit 1; }
repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
exec sudo systemd-run --wait --pipe --collect --unit="offkeep-update-$(date +%s)-$$" \
  --property="MemoryMax=$7" --property=MemorySwapMax=0 \
  --property=WorkingDirectory="$repo_root" \
  /usr/bin/unshare --net --mount --propagation private /bin/bash -c '
    set -euo pipefail
    ip link set lo up
    # Hide the publisher archives from the install, which include its own base.
    mount -t tmpfs -o size=4096,mode=000 tmpfs "$1/lab/state/fixtures/zim-sources"
    exec sudo -u lab "$2" "$1/experiments/updates/update_measure.py" "$3" "$4" "$5" \
      --trusted-manifest "$6" --reader "$7" --memory-max "$8"
  ' bash "$repo_root" "$1" "$2" "$3" "$4" "$5" "$6" "$7"
