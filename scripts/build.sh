#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
FRONTEND_PATH="$PROJECT_ROOT/frontend"
BACKEND_PATH="$PROJECT_ROOT/backend"
SETUP_SCRIPT="$BACKEND_PATH/setup_cython.py"
STATE_DIR="$PROJECT_ROOT/runtime/.state"
BUILD_MARKER="$STATE_DIR/built.json"

SKIP_FRONTEND="${SKIP_FRONTEND:-0}"
SKIP_BACKEND="${SKIP_BACKEND:-0}"

if [[ "${1:-}" == "--skip-frontend" ]]; then
  SKIP_FRONTEND=1
fi
if [[ "${1:-}" == "--skip-backend" ]]; then
  SKIP_BACKEND=1
fi

# ── Frontend ────────────────────────────────────────────────────────
if [[ "$SKIP_FRONTEND" -ne 1 ]]; then
  echo "=== Building frontend ==="
  if [[ ! -f "$FRONTEND_PATH/package.json" ]]; then
    echo "frontend/package.json not found." >&2
    exit 1
  fi
  cd "$FRONTEND_PATH"
  if ! command -v npm &>/dev/null; then
    echo "npm not found. Install Node.js to build the frontend." >&2
    exit 1
  fi
  echo "  npm install..."
  npm install --silent
  echo "  npm run build..."
  npm run build --silent

  if [[ ! -f "$FRONTEND_PATH/dist/index.html" ]]; then
    echo "Frontend build output not found: frontend/dist/index.html" >&2
    exit 1
  fi
  echo "  Frontend build complete: frontend/dist/"
  echo ""
fi

# ── Backend ─────────────────────────────────────────────────────────
if [[ "$SKIP_BACKEND" -ne 1 ]]; then
  echo "=== Building backend (Cython) ==="

  PYTHON_EXE=""
  for candidate in \
    "$PROJECT_ROOT/runtime/linux/python/bin/python" \
    "$(command -v python3 2>/dev/null || true)" \
    "$(command -v python 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      if "$candidate" -c "import Cython" >/dev/null 2>&1; then
        PYTHON_EXE="$candidate"
        break
      fi
    fi
  done

  if [[ -z "$PYTHON_EXE" ]]; then
    echo "  Cython not found in any Python. Installing into runtime Python..."
    RUNTIME_PYTHON="$PROJECT_ROOT/runtime/linux/python/bin/python"
    if [[ ! -x "$RUNTIME_PYTHON" ]]; then
      echo "Runtime Python not found at runtime/linux/python/bin/python. Cannot install Cython." >&2
      exit 1
    fi
    "$RUNTIME_PYTHON" -m pip install cython --break-system-packages 2>&1 | tail -1
    PYTHON_EXE="$RUNTIME_PYTHON"
  fi

  echo "  Python: $PYTHON_EXE"
  echo "  Compiling backend/app/**/*.py → backend/dist/.so"

  cd "$BACKEND_PATH"

  # Clean previous build artifacts and dist
  rm -rf "$BACKEND_PATH/build"
  rm -rf "$BACKEND_PATH/dist"

  if ! "$PYTHON_EXE" "$SETUP_SCRIPT" build_ext --build-lib dist; then
    echo "Cython compilation failed." >&2
    exit 1
  fi

  # Remove the cython build cache
  rm -rf "$BACKEND_PATH/build"

  # Remove __pycache__ directories from dist
  find "$BACKEND_PATH/dist" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

  # Verify compilation from dist/
  echo "  Verifying compilation..."
  cd "$BACKEND_PATH/dist"
  if ! "$PYTHON_EXE" -c "from app.main import app; print('  Import OK')"; then
    echo "Post-build import check failed. The compiled backend cannot be imported." >&2
    exit 1
  fi

  echo "  Backend build complete."
  echo ""
fi

# ── Orchestrator sidecar ────────────────────────────────────────────
# 口径对齐 build.ps1：编译 orchestrator/app → orchestrator/dist（.so，源码不进包）；
# 依赖装成可重定位的 orchestrator/site-packages（pip --target，替代 .venv）。
# 可选模块：orchestrator/app 不存在时跳过（AI copilot 回退直连模式）。
if [[ "$SKIP_BACKEND" -ne 1 && -f "$PROJECT_ROOT/orchestrator/setup_cython.py" && -d "$PROJECT_ROOT/orchestrator/app" ]]; then
  echo "=== Building orchestrator (Cython + site-packages) ==="
  ORCH_PATH="$PROJECT_ROOT/orchestrator"

  # 复用后端构建用的 Cython 解释器；后端被 skip 时重新找
  ORCH_PYTHON=""
  for candidate in \
    "$PROJECT_ROOT/runtime/linux/python/bin/python" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      if "$candidate" -c "import Cython" >/dev/null 2>&1; then
        ORCH_PYTHON="$candidate"
        break
      fi
    fi
  done
  if [[ -z "$ORCH_PYTHON" ]]; then
    echo "Cython not found for orchestrator build. Install cython into runtime/linux/python first." >&2
    exit 1
  fi

  rm -rf "$ORCH_PATH/build" "$ORCH_PATH/dist"

  if ! (cd "$ORCH_PATH" && "$ORCH_PYTHON" setup_cython.py build_ext --build-lib dist); then
    echo "Orchestrator Cython compilation failed." >&2
    exit 1
  fi
  rm -rf "$ORCH_PATH/build"
  find "$ORCH_PATH/dist" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

  # site-packages：口径对齐 build.ps1 —— agentscope 缺失时整目录重装
  if [[ ! -d "$ORCH_PATH/site-packages/agentscope" ]]; then
    echo "  Installing orchestrator deps into site-packages (pip --target)..."
    if [[ -d "$ORCH_PATH/site-packages" ]]; then
      rm -rf "$ORCH_PATH/site-packages"
    fi
    "$ORCH_PYTHON" -m pip install --target "$ORCH_PATH/site-packages" -r "$ORCH_PATH/requirements.txt"
    if [[ $? -ne 0 ]]; then
      echo "Failed to install orchestrator requirements into site-packages." >&2
      exit 1
    fi
  else
    echo "  orchestrator/site-packages up to date, skipping install."
  fi

  # 验证：部署布局可导入（dist 里的 app + site-packages 依赖）
  echo "  Verifying orchestrator deployment layout import..."
  if ! (cd "$ORCH_PATH" && PYTHONPATH="$ORCH_PATH/site-packages" "$ORCH_PYTHON" -c "import sys; sys.path.insert(0, 'dist'); from app.main import app; print('  Orchestrator import OK')"); then
    echo "Orchestrator deployment layout import check failed." >&2
    exit 1
  fi
  echo "  Orchestrator build complete."
  echo ""
fi

# ── Marker ──────────────────────────────────────────────────────────
mkdir -p "$STATE_DIR"
cat > "$BUILD_MARKER" <<EOF
{
  "builtAt": "$(date -Iseconds)",
  "platform": "linux"
}
EOF

echo "=== Build complete ==="
echo "  Frontend: frontend/dist/"
echo "  Backend:  backend/app/ (compiled .so)"
echo ""
echo "Next: bash ./scripts/package.sh"
