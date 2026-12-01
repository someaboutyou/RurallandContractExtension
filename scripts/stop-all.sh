#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── AI orchestrator sidecar（pid 文件口径对齐 start-all.ps1）──
ORCH_PID_FILE="$PROJECT_ROOT/runtime/.state/orchestrator.pid"
if [[ -f "$ORCH_PID_FILE" ]]; then
  ORCH_PID="$(cat "$ORCH_PID_FILE" 2>/dev/null || true)"
  if [[ -n "$ORCH_PID" ]] && kill -0 "$ORCH_PID" 2>/dev/null; then
    kill "$ORCH_PID" 2>/dev/null || true
    echo "Orchestrator stopped (pid $ORCH_PID)."
  else
    echo "Orchestrator is not running."
  fi
  rm -f "$ORCH_PID_FILE"
fi

"$SCRIPT_DIR/stop-geoserver.sh"
"$SCRIPT_DIR/stop-redis.sh"
"$SCRIPT_DIR/stop-postgres.sh"
