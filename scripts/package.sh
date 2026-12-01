#!/usr/bin/env bash
# Linux 部署包打包脚本（口径对齐 package.ps1，2026-11-30 重写）。
# ⛔ 必须在 Linux 构建机上执行：backend/orchestrator 的 Cython 产物是
#   平台相关的（.so），Windows 上出不了 Linux 包。
# 前置条件：runtime/linux/ 便携运行时已就位（python/jdk/geoserver/postgresql/redis）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_NAME="$(basename "$PROJECT_ROOT")"
VERSION="${1:-0.1.0}"
SKIP_BUILD="${SKIP_BUILD:-0}"
# ⛔ 文件名必须带时分：同一天多次打包会产生同名包（2026-10-18 Windows 侧踩过）
DATE_SUFFIX=$(date +%Y%m%d-%H%M)
OUTPUT_NAME="${PROJECT_NAME}-linux-v${VERSION}-${DATE_SUFFIX}"
OUTPUT_DIR="${OUTPUT_DIR:-$PROJECT_ROOT/dist}"
RUNTIME_LINUX="$PROJECT_ROOT/runtime/linux"

mkdir -p "$OUTPUT_DIR"

# ── Build ───────────────────────────────────────────────────────────
if [[ "$SKIP_BUILD" -ne 1 ]]; then
  echo "=== Running build (frontend + backend + orchestrator) ==="
  "$SCRIPT_DIR/build.sh"
  echo ""
else
  echo "Skipping build (SKIP_BUILD=1). Using existing build artifacts."
  if [[ ! -f "$PROJECT_ROOT/frontend/dist/index.html" ]]; then
    echo "WARNING: frontend/dist/ not found. Package will not include frontend UI."
  fi
  if [[ ! -d "$PROJECT_ROOT/backend/dist/app" ]]; then
    echo "ERROR: backend/dist/app not found. Run build first." >&2
    exit 1
  fi
fi

# ── Copy to temp ────────────────────────────────────────────────────
TEMP_DIR="$(mktemp -d)/pkg-${PROJECT_NAME}"
echo "Copying project to temporary packaging directory..."
echo "  Source: $PROJECT_ROOT"
echo "  Temp:   $TEMP_DIR"

mkdir -p "$TEMP_DIR"

# ⛔ 排除清单对齐 package.ps1：
# - backend/dist、orchestrator 由下方流程"显式重新拷入"，主 rsync 先排除；
# - runtime 数据目录、运行业务数据、授权文件不进包（干净部署件）；
# - runtime/temp 曾混入 1.2G 测试 TIFF（占包体积 76%+）；
# - ⛔ runtime/windows 不进 Linux 包（对称：Windows 包 package.ps1 排除 runtime/linux）。
rsync -a \
  --exclude='runtime/data' \
  --exclude='runtime/logs' \
  --exclude='runtime/.state' \
  --exclude='runtime/temp' \
  --exclude='runtime/windows' \
  --exclude='runtime/linux/conda-pkgs' \
  --exclude='runtime/linux/geoserver/data_dir/gwc' \
  --exclude='runtime/linux/geoserver/data_dir/gwc-layers' \
  --exclude='runtime/linux/geoserver/data_dir/logs' \
  --exclude='runtime/linux/geoserver/data_dir/workspaces' \
  --exclude='runtime/linux/jdk/jmods' \
  --exclude='runtime/linux/jdk/include' \
  --exclude='runtime/linux/jdk/demo' \
  --exclude='runtime/linux/jdk/man' \
  --exclude='runtime/linux/python/include' \
  --exclude='runtime/linux/postgresql/include' \
  --exclude='runtime/linux/postgresql/conda-meta' \
  --exclude='runtime/linux/redis/conda-meta' \
  --exclude='frontend' \
  --exclude='backend/app' \
  --exclude='backend/__pycache__' \
  --exclude='backend/.venv' \
  --exclude='backend/.env' \
  --exclude='backend/build' \
  --exclude='backend/dist' \
  --exclude='backend/storage' \
  --exclude='backend/runtime' \
  --exclude='android' \
  --exclude='orchestrator' \
  --exclude='UIexe' \
  --exclude='datas' \
  --exclude='docs' \
  --exclude='.git' \
  --exclude='.claude' \
  --exclude='.workbuddy' \
  --exclude='.pytest_cache' \
  --exclude='.mypy_cache' \
  --exclude='dist' \
  --exclude='*.pyc' \
  --exclude='*.c' \
  --exclude='*.o' \
  --exclude='*.pdb' \
  --exclude='src.zip' \
  --exclude='*.md' \
  --exclude='*.docx' \
  --exclude='*.pdf' \
  --exclude='*.png' \
  --exclude='*.log' \
  --exclude='.DS_Store' \
  --exclude='Thumbs.db' \
  "$PROJECT_ROOT/" "$TEMP_DIR/"

# ── 显式拷入部署件（⛔ 必须在安全网删除之前，同 package.ps1 顺序）──

# 编译后的前端
if [[ -f "$PROJECT_ROOT/frontend/dist/index.html" ]]; then
  mkdir -p "$TEMP_DIR/frontend"
  rsync -a "$PROJECT_ROOT/frontend/dist" "$TEMP_DIR/frontend/"
else
  echo "WARNING: frontend/dist/index.html not found. Package will not include frontend UI."
fi

# 编译后的后端（.so）
if [[ -d "$PROJECT_ROOT/backend/dist" ]]; then
  mkdir -p "$TEMP_DIR/backend"
  rsync -a "$PROJECT_ROOT/backend/dist/" "$TEMP_DIR/backend/dist/"
else
  echo "ERROR: backend/dist/ not found. Run build first." >&2
  exit 1
fi

# 编译后的 orchestrator dist + site-packages + requirements.txt
# ⛔ .venv 与 app 源码永不进包（口径见 package.ps1）：
# - dist：Cython 编译产物（.so + 保留的 main.py 入口）；
# - site-packages：pip --target 安装的可重定位依赖。
ORCH_SOURCE="$PROJECT_ROOT/orchestrator"
if [[ -d "$ORCH_SOURCE/dist/app" ]]; then
  mkdir -p "$TEMP_DIR/orchestrator"
  rsync -a "$ORCH_SOURCE/dist" "$TEMP_DIR/orchestrator/dist"
else
  echo "ERROR: orchestrator/dist/app not found. Run build first (build.sh compiles orchestrator)." >&2
  exit 1
fi
if [[ -d "$ORCH_SOURCE/site-packages/agentscope" ]]; then
  rsync -a "$ORCH_SOURCE/site-packages" "$TEMP_DIR/orchestrator/site-packages"
else
  echo "ERROR: orchestrator/site-packages/agentscope not found. Run build first (build.sh installs orchestrator deps)." >&2
  exit 1
fi
if [[ -f "$ORCH_SOURCE/requirements.txt" ]]; then
  cp "$ORCH_SOURCE/requirements.txt" "$TEMP_DIR/orchestrator/requirements.txt"
fi

# ── 安全网：模式化删除（在显式拷入之后；已拷入目录跳过）──
# backend/dist.prev-* 等带通配的残留由这里清
find "$TEMP_DIR/backend" -maxdepth 1 -type d -name 'dist.prev-*' -exec rm -rf {} + 2>/dev/null || true
find "$TEMP_DIR/backend" -maxdepth 1 -type d -name 'build.prev-*' -exec rm -rf {} + 2>/dev/null || true
find "$TEMP_DIR" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true

# ── GeoServer 样式：datas 整体不随包走，但 geoserver-styles 是部署必需件 ──
# ⛔ 必须放在安全网删除之后。缺 SLD 的后果：图层照常发布但前端请求报
#   StyleNotDefined，地块整层看不见（2026-10-21 Windows 侧事故，Linux 同口径）。
STYLES_SOURCE="$PROJECT_ROOT/datas/geoserver-styles"
if [[ -f "$STYLES_SOURCE/survey_dk_result.sld" ]]; then
  mkdir -p "$TEMP_DIR/datas"
  rsync -a "$STYLES_SOURCE" "$TEMP_DIR/datas/geoserver-styles"
  echo "GeoServer styles copied: datas/geoserver-styles ($(find "$STYLES_SOURCE" -name '*.sld' | wc -l) sld files)"
else
  echo "ERROR: datas/geoserver-styles/survey_dk_result.sld not found. Packaging would ship GeoServer layers without styles (StyleNotDefined at request time)." >&2
  exit 1
fi

# ── Python 运行时去源码：.py → .pyc（sourceless），只对 temp 副本执行 ──
# ⛔ 绝不指向构建机的 runtime/linux/python（开发/构建期需要源码）。
# 用包内 linux python 跑（tag 与目标解释器一致，cpython-311）。
STRIP_SCRIPT="$SCRIPT_DIR/strip_python_sources.py"
BUNDLED_PYTHON="$TEMP_DIR/runtime/linux/python/bin/python3"
if [[ -x "$BUNDLED_PYTHON" ]]; then
  "$BUNDLED_PYTHON" "$STRIP_SCRIPT" "$TEMP_DIR/runtime/linux/python"
  echo "Python runtime stripped: .py sources converted to .pyc (sourceless)."

  if [[ -d "$TEMP_DIR/orchestrator/site-packages/agentscope" ]]; then
    "$BUNDLED_PYTHON" "$STRIP_SCRIPT" "$TEMP_DIR/orchestrator/site-packages"
    echo "Orchestrator site-packages stripped: .py sources converted to .pyc (sourceless)."
  fi
else
  echo "WARNING: bundled python not found ($BUNDLED_PYTHON); skipping source stripping." >&2
fi

# ── Package ─────────────────────────────────────────────────────────
ARCHIVE_PATH="$OUTPUT_DIR/${OUTPUT_NAME}.tar.gz"
echo "Creating archive: $ARCHIVE_PATH"
tar -czf "$ARCHIVE_PATH" -C "$TEMP_DIR" .

rm -rf "$(dirname "$TEMP_DIR")"

SIZE=$(du -h "$ARCHIVE_PATH" | cut -f1)

echo ""
echo "Package created: $ARCHIVE_PATH"
echo "Size: $SIZE"
echo ""
echo "Deployment steps on target machine:"
echo "  1. Extract ${OUTPUT_NAME}.tar.gz"
echo "  2. Run: bash ./scripts/install.sh"
echo "  3. Run: bash ./scripts/init.sh"
echo "  4. Run: bash ./scripts/start-all.sh"
echo "Runtime data note: Redis persistence is stored under runtime/data/redis and is excluded from packages."
