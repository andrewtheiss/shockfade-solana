#!/usr/bin/env bash
# Keep the ShockFade hourly cycle running against Pacifica TESTNET (live orders on the throwaway testnet account).
#   scripts/testnet_runner.sh start | stop | status
# Reads PACIFICA_* from ./.env (git-ignored). Logs: /workspace/solana-perps-submission-runs/ (outside the repo).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUNS="${SHOCKFADE_RUNS_DIR:-/workspace/solana-perps-submission-runs}"
PY="${SHOCKFADE_PYTHON:-python3}"
PIDFILE="$RUNS/runner.pid"
mkdir -p "$RUNS"
case "${1:-status}" in
  start)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then echo "already running (pid $(cat "$PIDFILE"))"; exit 0; fi
    cd "$ROOT"
    nohup "$PY" scripts/run_live.py --loop --live >>"$RUNS/runner.log" 2>&1 &
    echo $! >"$PIDFILE"; echo "started pid $! ; log $RUNS/runner.log" ;;
  stop)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then kill "$(cat "$PIDFILE")"; rm -f "$PIDFILE"; echo stopped; else echo "not running"; fi ;;
  status)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then echo "running (pid $(cat "$PIDFILE"))"; tail -n 5 "$RUNS/runner.log" 2>/dev/null || true; else echo "not running"; fi ;;
esac
