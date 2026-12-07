#!/usr/bin/env bash
# Control WAN isolation inside the disposable lab VM. Refuses to run anywhere else.
#   observe  - log new WAN connections (connected, N0)
#   isolate  - log and drop WAN traffic from the VM and its containers (isolated, N1)
#   off      - remove the offkeep-lab table
#   status   - print the table and counters
set -euo pipefail
[[ -f /etc/offkeep-lab-vm ]] || { echo "error: not the offkeep-lab VM; refusing to change firewall" >&2; exit 2; }
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mode="${1:-status}"
case "$mode" in
  observe|isolate)
    nft -f - <<NFT
table inet offkeep_lab
delete table inet offkeep_lab
NFT
    nft -f "$DIR/isolation.nft"
    if [[ "$mode" == isolate ]]; then
      nft add rule inet offkeep_lab wan_out counter drop
      nft add rule inet offkeep_lab wan_fwd counter drop
      # Close connections opened while connected so nothing survives isolation, and drop the
      # host resolver's cache so earlier lookups cannot answer for the WAN.
      conntrack -F >/dev/null 2>&1 || true
      resolvectl flush-caches 2>/dev/null || true
    fi
    echo "$mode" > /run/offkeep-lab-isolation ;;
  off)
    nft delete table inet offkeep_lab 2>/dev/null || true
    echo off > /run/offkeep-lab-isolation ;;
  status)
    cat /run/offkeep-lab-isolation 2>/dev/null || echo off
    nft list table inet offkeep_lab 2>/dev/null || true ;;
  *) echo "usage: $0 observe|isolate|off|status" >&2; exit 2 ;;
esac
