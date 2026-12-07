#!/usr/bin/env bash
# Connected preparation inside the lab VM: local names, server budget, uv, zimcheck, Python deps, Chromium, then each app.
# Usage (in the VM, from the checkout): lab/vm/guest-prepare.sh [app ...]
set -euo pipefail
[[ -f /etc/offkeep-lab-vm ]] || { echo "error: run this inside the offkeep-lab VM" >&2; exit 2; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=pins.env
source "$ROOT/lab/vm/pins.env"
cd "$ROOT"

# Add each lab name that /etc/hosts does not already resolve.
for name in $(grep -v '^#' lab/network/hosts | awk '{for (i = 2; i <= NF; i++) print $i}'); do
  grep -qE "[[:space:]]$name([[:space:]]|$)" /etc/hosts || echo "127.0.0.1 $name" | sudo tee -a /etc/hosts >/dev/null
done

if ! cmp -s lab/network/labserver.slice /etc/systemd/system/labserver.slice; then
  sudo install -m 0644 lab/network/labserver.slice /etc/systemd/system/labserver.slice
  sudo systemctl daemon-reload
fi

if [[ "$(uv --version 2>/dev/null)" != "uv $UV_VERSION"* ]]; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/uv.tgz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-unknown-linux-gnu.tar.gz"
  echo "$UV_AARCH64_LINUX_SHA256  $tmp/uv.tgz" | sha256sum -c - >/dev/null
  tar -xzf "$tmp/uv.tgz" -C "$tmp"
  sudo install -m 0755 "$tmp"/uv-aarch64-unknown-linux-gnu/uv /usr/local/bin/uv
  rm -rf "$tmp"
fi

if [[ "$(zimcheck --version 2>/dev/null | head -1)" != *"$ZIM_TOOLS_VERSION"* ]]; then
  tmp="$(mktemp -d)"
  name="zim-tools_linux-aarch64-$ZIM_TOOLS_VERSION"
  curl -fsSL -o "$tmp/zim-tools.tgz" "https://download.openzim.org/release/zim-tools/$name.tar.gz"
  echo "$ZIM_TOOLS_AARCH64_LINUX_SHA256  $tmp/zim-tools.tgz" | sha256sum -c - >/dev/null
  tar -xzf "$tmp/zim-tools.tgz" -C "$tmp"
  sudo install -m 0755 "$tmp/$name/zimcheck" /usr/local/bin/zimcheck
  rm -rf "$tmp"
fi

uv sync --locked
# The isolation probe sidecar (offkeep_lab.isolation.PROBE_IMAGE), so probes work offline.
docker pull -q "$(uv run --locked python -c 'from offkeep_lab.isolation import PROBE_IMAGE; print(PROBE_IMAGE)')" >/dev/null
uv run --locked playwright install --with-deps chromium

for app in "$@"; do
  "lab/apps/$app/prepare.sh"
done
