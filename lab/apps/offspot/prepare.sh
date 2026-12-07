#!/usr/bin/env bash
# Connected preparation of the Offspot Metrics recipe. Run inside the lab VM.
# Starts from a clean state (empty database, empty log folder), pulls the pinned image and checks
# that the API answers.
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
rm -rf "$repo/lab/state/apps/offspot/logs"
mkdir -p "$repo/lab/state/apps/offspot/logs"

echo "Pulling the pinned image"
dc pull --quiet

echo "Starting Offspot Metrics"
dc up --detach --wait --wait-timeout 180
curl -fsS http://metrics.lab:8085/api/v1/aggregations
echo
echo "Offspot Metrics ready at http://metrics.lab:8085/"
