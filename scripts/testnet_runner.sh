#!/usr/bin/env bash
# Back-compat alias: the runner is network-agnostic now (see scripts/live_runner.sh). Point ./.env at testnet to use it there.
exec "$(dirname "$0")/live_runner.sh" "$@"
