#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_ROOT="$PROJECT_ROOT/runtime"
REDIS_CLI="$RUNTIME_ROOT/linux/redis/bin/redis-cli"
PID_FILE="$RUNTIME_ROOT/.state/redis.pid"
PORT="${REDIS_PORT:-16379}"

if [[ -x "$REDIS_CLI" ]] && "$REDIS_CLI" -h 127.0.0.1 -p "$PORT" ping >/dev/null 2>&1; then
  "$REDIS_CLI" -h 127.0.0.1 -p "$PORT" shutdown nosave >/dev/null 2>&1 || true
  echo "Redis stopped (port $PORT)."
elif [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    echo "Redis stopped (pid $PID)."
  else
    echo "Redis is not running."
  fi
else
  echo "Redis is not running."
fi

rm -f "$PID_FILE"
