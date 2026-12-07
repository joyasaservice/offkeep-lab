#!/usr/bin/env bash
# Connected preparation of the Caddy recipe. Run inside the lab VM.
# Pulls the pinned image, starts Caddy with an empty access log and checks the health route.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"

if [[ ! -e /etc/offkeep-lab-vm ]]; then
  echo "Refusing to run: /etc/offkeep-lab-vm not found. Run this inside the lab VM." >&2
  exit 1
fi

dc() { docker compose --project-directory "$here" "$@"; }

echo "Removing any earlier state"
dc down --volumes --remove-orphans --timeout 30
mkdir -p "$repo/lab/state/apps/caddy/logs"
# Caddy also mounts the code folder of Matomo. Make it here, or Docker makes it as root.
mkdir -p "$repo/lab/state/apps/matomo/html"

echo "Pulling the pinned image"
dc pull --quiet

echo "Starting Caddy"
dc up --detach --wait --wait-timeout 120
dc exec -T caddy sh -c ': > /logs/caddy_access_logs.json'
curl -fsS -o /dev/null http://127.0.0.1/healthz
echo "Caddy ready on port 80 (site http://kiwix.lab, proxying kiwix-serve on 127.0.0.1:8090)"
