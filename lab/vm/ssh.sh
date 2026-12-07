#!/usr/bin/env bash
# Run a command in the lab VM (or open a shell).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_ssh "$@"
