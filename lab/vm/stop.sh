#!/usr/bin/env bash
# Shut the lab VM down cleanly, then make sure QEMU has exited.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ -f "$LAB_PID" ]] || { echo "lab VM not running"; exit 0; }
pid="$(cat "$LAB_PID")"
lab_ssh 'sudo systemctl poweroff' 2>/dev/null || true
for _ in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 2; done
kill "$pid" 2>/dev/null || true
rm -f "$LAB_PID"
