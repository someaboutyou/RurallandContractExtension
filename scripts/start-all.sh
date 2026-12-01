#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_ROOT="$PROJECT_ROOT/runtime"
STATE_DIR="$RUNTIME_ROOT/.state"
INSTALL_MARKER="$STATE_DIR/installed.json"
INIT_MARKER="$STATE_DIR/initialized.json"
RUNTIME_ENV_FILE="$STATE_DIR/runtime.env"
LOG_DIR="$RUNTIME_ROOT/logs"

if [[ ! -f "$INSTALL_MARKER" ]]; then
  echo "System is not installed yet. Running install..."
  "$SCRIPT_DIR/install.sh"
  if [[ ! -f "$INSTALL_MARKER" ]]; then
    echo "Install did not complete. Marker was not created: $INSTALL_MARKER" >&2
    exit 1
  fi
fi

if [[ ! -f "$INIT_MARKER" ]]; then
  echo "System is installed but not initialized yet. Running init..."
  "$SCRIPT_DIR/init.sh"
  if [[ ! -f "$INIT_MARKER" ]]; then
    echo "Initialization did not complete. Marker was not created: $INIT_MARKER" >&2
    exit 1
  fi
fi

if [[ ! -f "$RUNTIME_ENV_FILE" ]]; then
  echo "Runtime config was not found. Refreshing initialization metadata..."
  "$SCRIPT_DIR/init.sh" --force
  if [[ ! -f "$RUNTIME_ENV_FILE" ]]; then
    echo "Runtime config was not created: $RUNTIME_ENV_FILE" >&2
    exit 1
  fi
fi

set -a
# shellcheck disable=SC1090
source "$RUNTIME_ENV_FILE"
set +a

export DATABASE_HOST="${DATABASE_HOST:-127.0.0.1}"
export DATABASE_PORT="${DATABASE_PORT:-15432}"
export DATABASE_NAME="${DATABASE_NAME:-erlunyanbao}"
export DATABASE_USER="${DATABASE_USER:-RurallandContractExtension}"
export DATABASE_PASSWORD="${DATABASE_PASSWORD:-RurallandContractExtension}"

PG_DATA_DIR="$RUNTIME_ROOT/data/pgdata"
if [[ "$DATABASE_PASSWORD" == "RurallandContractExtension" && -f "$PG_DATA_DIR/PG_VERSION" ]]; then
  echo "Database password is still the default value. Re-initializing with a random password..."
  "$SCRIPT_DIR/init.sh" --force
  if [[ ! -f "$RUNTIME_ENV_FILE" ]]; then
    echo "Re-initialization failed. Runtime config was not created." >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$RUNTIME_ENV_FILE"
  set +a
  export DATABASE_HOST="${DATABASE_HOST:-127.0.0.1}"
  export DATABASE_PORT="${DATABASE_PORT:-15432}"
  export DATABASE_NAME="${DATABASE_NAME:-erlunyanbao}"
  export DATABASE_USER="${DATABASE_USER:-RurallandContractExtension}"
  export DATABASE_PASSWORD="${DATABASE_PASSWORD:-RurallandContractExtension}"
fi

"$SCRIPT_DIR/start-postgres.sh"
"$SCRIPT_DIR/start-redis.sh"
"$SCRIPT_DIR/start-geoserver.sh"

FRONTEND_DIST="$PROJECT_ROOT/frontend/dist/index.html"
if [[ ! -f "$FRONTEND_DIST" ]]; then
  echo "Frontend build not found: frontend/dist/"
  echo "The backend will serve API and docs, but no frontend UI."
fi

cd "$PROJECT_ROOT/backend/dist"
if [[ -x "$PROJECT_ROOT/runtime/linux/python/bin/python" ]]; then
  PYTHON_CMD="$PROJECT_ROOT/runtime/linux/python/bin/python"
else
  echo "Python not found. Put portable Python under runtime/linux/python." >&2
  exit 1
fi

if ! "$PYTHON_CMD" -c "import fastapi, uvicorn, sqlalchemy, psycopg, pydantic_settings, fiona" >/dev/null 2>&1; then
  echo "Backend Python dependencies are missing in runtime/linux/python. Install backend/requirements.txt into the bundled runtime Python before deployment." >&2
  exit 1
fi

echo ""
echo "PostGIS:   127.0.0.1:${DATABASE_PORT}/${DATABASE_NAME}"
echo "Redis:     127.0.0.1:${REDIS_PORT:-16379}"
echo "GeoServer: http://127.0.0.1:${GEOSERVER_PORT:-8080}/geoserver"
echo "Backend:   http://127.0.0.1:8000"
if [[ -f "$FRONTEND_DIST" ]]; then
  echo "Frontend:  http://127.0.0.1:8000 (served by backend)"
fi

# ── AI orchestrator sidecar (AgentScope, port 8010) ──────────────────
# 可选模块：无部署布局时跳过（AI copilot 回退直连模式）。
# 部署布局：orchestrator/dist（编译 .so）+ orchestrator/site-packages，
# 由 runtime/linux/python 运行（口径对齐 start-all.ps1）。
ORCH_APP_DIR="$PROJECT_ROOT/orchestrator/dist"
ORCH_SITE_PKGS="$PROJECT_ROOT/orchestrator/site-packages"
ORCH_PORT=8010
ORCH_STATE_DIR="$RUNTIME_ROOT/.state"
if [[ -f "$ORCH_APP_DIR/app/main.py" && -d "$ORCH_SITE_PKGS/agentscope" ]]; then
  if (exec 3<>"/dev/tcp/127.0.0.1/$ORCH_PORT") 2>/dev/null; then
    exec 3>&- 3<&- 2>/dev/null || true
    echo "AI orchestrator already listening on port $ORCH_PORT, skipping start."
    ORCH_LISTENING=1
  else
    echo "Starting AI orchestrator on port $ORCH_PORT..."
    (
      cd "$PROJECT_ROOT"
      PYTHONPATH="$ORCH_SITE_PKGS" \
      PYTHONNOUSERSITE=1 \
      nohup "$PYTHON_CMD" -m uvicorn app.main:app \
        --app-dir "$ORCH_APP_DIR" \
        --host 127.0.0.1 --port "$ORCH_PORT" \
        > "$LOG_DIR/orchestrator.log" 2>&1 &
      echo $! > "$ORCH_STATE_DIR/orchestrator.pid"
    )
    ORCH_LISTENING=0
    for _ in $(seq 1 10); do
      if (exec 3<>"/dev/tcp/127.0.0.1/$ORCH_PORT") 2>/dev/null; then
        exec 3>&- 3<&- 2>/dev/null || true
        ORCH_LISTENING=1
        break
      fi
      sleep 1
    done
    if [[ "$ORCH_LISTENING" -ne 1 ]]; then
      echo "WARNING: AI orchestrator did not bind port $ORCH_PORT within 10s; check runtime/logs/orchestrator.log"
    fi
  fi
else
  echo "Orchestrator runtime not found (no deploy layout), AI copilot falls back to direct mode."
  ORCH_LISTENING=0
fi
if [[ "${ORCH_LISTENING:-0}" -eq 1 ]]; then
  echo "Copilot:   http://127.0.0.1:$ORCH_PORT (AI orchestrator)"
fi

"$PYTHON_CMD" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
