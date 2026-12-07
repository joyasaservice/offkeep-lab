#!/usr/bin/env bash
# push: copy this checkout into the VM. pull: copy each experiment results/ folder to the host.
# pull-all: copy the raw runs/ folders also.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
rsh="ssh -i $LAB_KEY -p $VM_SSH_PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR"
guest="$LAB_USER@127.0.0.1:$LAB_GUEST_REPO"
case "${1:-}" in
  push)
    rsync -a --delete -e "$rsh" \
      --exclude .git --exclude .venv --exclude .DS_Store --exclude dist \
      --exclude .ruff_cache --exclude .pytest_cache --exclude __pycache__ \
      --exclude lab/state --exclude "experiments/*/runs" --exclude "experiments/*/results" \
      "$LAB_ROOT/" "$guest/" ;;
  pull)
    rsync -a --update -e "$rsh" --prune-empty-dirs \
      --include "*/" --include "*/results/**" --exclude "*" \
      "$guest/experiments/" "$LAB_ROOT/experiments/" ;;
  pull-all)
    rsync -a --update -e "$rsh" --prune-empty-dirs \
      --include "*/" --include "*/results/**" --include "*/runs/**" --exclude "*" \
      "$guest/experiments/" "$LAB_ROOT/experiments/" ;;
  *) fail "usage: $0 push|pull|pull-all" ;;
esac
