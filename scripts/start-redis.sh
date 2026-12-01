#!/usr/bin/env bash
# Linux 版 Redis 启动脚本（口径对齐 start-redis.ps1）。
# Redis 为可选依赖：后端 data_import_progress 在无 Redis 时回退内存。
# 便携 Redis 位置：runtime/linux/redis（conda-forge redis，RPATH 自包含）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_ROOT="$PROJECT_ROOT/runtime"
REDIS_HOME="$RUNTIME_ROOT/linux/redis"
REDIS_BIN="$REDIS_HOME/bin"
REDIS_DATA="$RUNTIME_ROOT/data/redis"
LOG_DIR="$RUNTIME_ROOT/logs"
STATE_DIR="$RUNTIME_ROOT/.state"
REDIS_SERVER="$REDIS_BIN/redis-server"
REDIS_CLI="$REDIS_BIN/redis-cli"
REDIS_LOG="$LOG_DIR/redis.log"
PORT="${REDIS_PORT:-16379}"
REDIS_HOST="127.0.0.1"

require_file() {
  if [[ ! -e "$1" ]]; then
    echo "$2" >&2
    exit 1
  fi
}

redis_ready() {
  [[ "$("$REDIS_CLI" -h "$REDIS_HOST" -p "$PORT" ping 2>/dev/null | tr -d '[:space:]')" == "PONG" ]]
}

port_in_use() {
  # bash 无内建探活，用 /dev/tcp 试连
  (exec 3<>"/dev/tcp/$REDIS_HOST/$PORT") 2>/dev/null || return 1
  exec 3>&- 3<&- 2>/dev/null || true
  return 0
}

require_file "$REDIS_SERVER" "Redis server not found: $REDIS_SERVER. Put portable Redis under runtime/linux/redis."
require_file "$REDIS_CLI" "Redis CLI not found: $REDIS_CLI"

mkdir -p "$REDIS_DATA" "$LOG_DIR" "$STATE_DIR"

if redis_ready; then
  echo "Redis is already running on ${REDIS_HOST}:$PORT."
else
  if port_in_use; then
    echo "Port $PORT is already in use and does not respond as Redis." >&2
    exit 1
  fi
  echo "Starting Redis on ${REDIS_HOST}:$PORT..."
  nohup "$REDIS_SERVER" \
    --bind "$REDIS_HOST" \
    --port "$PORT" \
    --dir "$REDIS_DATA" \
    --dbfilename dump.rdb \
    --appendonly yes \
    --appendfilename appendonly.aof \
    --daemonize no \
    > "$REDIS_LOG" 2>&1 &
  echo $! > "$STATE_DIR/redis.pid"

  for _ in $(seq 1 40); do
    if redis_ready; then break; fi
    sleep 0.5
  done
  if ! redis_ready; then
    echo "Redis startup timed out. Check $REDIS_LOG" >&2
    exit 1
  fi
fi

export REDIS_HOST="$REDIS_HOST"
export REDIS_PORT="$PORT"
export REDIS_DB="0"
export REDIS_KEY_PREFIX="rlce"

echo "Redis ready: ${REDIS_HOST}:$PORT"
echo "Redis data: $REDIS_DATA"
