#!/usr/bin/env bash
# Connected preparation of kiwix-serve inside the lab VM: pull the pinned image.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p ../../state/apps/kiwix/serve
docker compose pull -q
