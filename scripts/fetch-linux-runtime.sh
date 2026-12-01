#!/usr/bin/env bash
# Linux 便携运行时拉取脚本（2026-11-30 首次执行记录，换构建机可重跑）。
#
# 在 Windows 构建机上、Git Bash 里执行：bash scripts/fetch-linux-runtime.sh
# 产出：runtime/linux/{python,jdk,geoserver,postgresql,redis}
#
# ⛔ 前置：micromamba.exe（脚本会经 ghfast 下载）；GeoServer 直接复用
#   runtime/windows/geoserver（官方 bin 包跨平台，含 startup.sh）。
# ⛔ MSYS tar 无法建符号链接（Operation not permitted），python/jdk 的
#   链接文件用「复制」替代（见 fix_python_links / fix_jdk_layout）。
# ⛔ micromamba 跨平台建环境必须设 CONDA_OVERRIDE_GLIBC=2.17
#   （Windows 上探测不到 glibc，求解器会报 __glibc missing）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LINUX_RT="$PROJECT_ROOT/runtime/linux"
FETCH_DIR="$PROJECT_ROOT/runtime/temp/linux-fetch"
mkdir -p "$FETCH_DIR"
cd "$FETCH_DIR"

CURL="curl -fsSL --ssl-no-revoke --retry 3"
# Windows schannel 吊销检查走不通（CRYPT_E_REVOCATION_OFFLINE），必须 --ssl-no-revoke
GHFAST="https://ghfast.top/https://github.com"   # GitHub 加速（ghfast.top 挂了换 gh-proxy.com 等）

# ── 1. micromamba（win-64）───────────────────────────────────────────
if [[ ! -x ./micromamba.exe ]]; then
  echo "== micromamba"
  $CURL -o micromamba-fast.tar.bz2 \
    "$GHFAST/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64.tar.bz2"
  mkdir -p mm && tar xjf micromamba-fast.tar.bz2 -C mm
  cp "$(find mm -name micromamba.exe | head -1)" ./micromamba.exe
fi
export MAMBA_ROOT_PREFIX="$FETCH_DIR/mamba-root"
CONDA_FORGE="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"

# ── 2. CPython 3.11.9（python-build-standalone，与 Windows 运行时同版本）──
# npmmirror 镜像；直连为 github astral-sh/python-build-standalone release 20240415
if [[ ! -x "$LINUX_RT/python/bin/python3.11" ]]; then
  echo "== CPython 3.11.9"
  $CURL -o cpython-3.11.9-linux.tar.gz \
    "https://registry.npmmirror.com/-/binary/python-build-standalone/20240415/cpython-3.11.9+20240415-x86_64-unknown-linux-gnu-install_only.tar.gz"
  mkdir -p "$LINUX_RT/python"
  tar xzf cpython-3.11.9-linux.tar.gz -C "$LINUX_RT/python"
  # tar 包自带顶层 python/ 目录，拍平
  if [[ -d "$LINUX_RT/python/python" ]]; then
    (cd "$LINUX_RT/python" && mv python/* . && rmdir python)
  fi
  # MSYS 建不了 symlink → 用复制
  (cd "$LINUX_RT/python" \
    && cp bin/python3.11 bin/python3 \
    && cp bin/python3.11 bin/python \
    && cp lib/libpython3.11.so.1.0 lib/libpython3.11.so)
fi

# ── 3. JDK 17（Temurin，tuna Adoptium 镜像；Windows 侧为 Oracle 17.0.11）──
if [[ ! -x "$LINUX_RT/jdk/bin/java" ]]; then
  echo "== Temurin JDK 17"
  JDK_TAR="OpenJDK17U-jdk_x64_linux_hotspot_17.0.21.1_2.tar.gz"
  $CURL -o temurin17-linux-x64.tar.gz \
    "https://mirrors.tuna.tsinghua.edu.cn/Adoptium/17/jdk/x64/linux/$JDK_TAR"
  rm -rf jdk-extract && mkdir -p jdk-extract
  tar xzf temurin17-linux-x64.tar.gz -C jdk-extract
  rm -rf "$LINUX_RT/jdk" && mkdir -p "$LINUX_RT/jdk"
  cp -r jdk-extract/jdk-17.0.21.1+2/* "$LINUX_RT/jdk/"
fi

# ── 4. GeoServer（直接复用 Windows 侧：官方 bin 包跨平台，含 startup.sh）──
if [[ ! -x "$LINUX_RT/geoserver/bin/startup.sh" ]]; then
  echo "== GeoServer 2.28.3（复用 runtime/windows/geoserver）"
  rm -rf "$LINUX_RT/geoserver" && mkdir -p "$LINUX_RT/geoserver"
  (cd "$PROJECT_ROOT/runtime/windows/geoserver" && tar cf - \
    --exclude='data_dir/gwc' --exclude='data_dir/gwc-layers' \
    --exclude='data_dir/logs' --exclude='data_dir/workspaces' \
    --exclude='data_dir/demodata' --exclude='logs' \
    --exclude='hs_err_pid*.log' --exclude='replay_pid*.log' .) \
    | (cd "$LINUX_RT/geoserver" && tar xf -)
fi

# ── 5. PostgreSQL 15 + PostGIS（conda-forge linux-64 跨平台环境）──────
# ⛔ Windows 上 micromamba 解包会在 symlink 处大面积失败（无符号链接权限），
#   实际流程 = dry-run 出清单 + scripts/assemble_conda_env.py 手工解包
#   （symlink 全部转文件复制，含链式指向多轮收敛）。
#   在 Linux 构建机上跑本脚本时，可直接用 micromamba create（symlink 原生可用）。
if [[ ! -x "$LINUX_RT/postgresql/bin/pg_ctl" ]]; then
  echo "== PostgreSQL 15 + PostGIS"
  rm -f "$LINUX_RT/postgresql/.gitkeep" 2>/dev/null || true
  export CONDA_OVERRIDE_GLIBC=2.17 CONDA_OVERRIDE_LINUX=5.10
  if [[ "$(uname -s)" == "Linux" ]]; then
    ./micromamba.exe create -y -p "$LINUX_RT/postgresql" --platform linux-64 \
      -c "$CONDA_FORGE" "postgresql=15" postgis
  else
    ./micromamba.exe create -y --dry-run --json \
      -p "$LINUX_RT/postgresql" --platform linux-64 \
      -c "$CONDA_FORGE" "postgresql=15" postgis > pg-dryrun.json
    "$PROJECT_ROOT/runtime/windows/python/python.exe" -c \
      "import json; d=json.load(open('pg-dryrun.json')); d['actions']['FETCH']=d['actions']['LINK']; json.dump(d, open('pg-plan-full.json','w'))"
    "$PROJECT_ROOT/runtime/windows/python/python.exe" \
      "$SCRIPT_DIR/assemble_conda_env.py" --plan pg-plan-full.json \
      --prefix "$LINUX_RT/postgresql" --cache "$LINUX_RT/conda-pkgs"
  fi
fi

# ── 6. Redis（conda-forge linux-64，便携单包）────────────────────────
if [[ ! -x "$LINUX_RT/redis/bin/redis-server" ]]; then
  echo "== Redis"
  rm -f "$LINUX_RT/redis/.gitkeep" 2>/dev/null || true
  export CONDA_OVERRIDE_GLIBC=2.17 CONDA_OVERRIDE_LINUX=5.10
  if [[ "$(uname -s)" == "Linux" ]]; then
    ./micromamba.exe create -y -p "$LINUX_RT/redis" --platform linux-64 \
      -c "$CONDA_FORGE" redis
  else
    ./micromamba.exe create -y --dry-run --json \
      -p "$LINUX_RT/redis" --platform linux-64 \
      -c "$CONDA_FORGE" redis > redis-dryrun.json
    "$PROJECT_ROOT/runtime/windows/python/python.exe" -c \
      "import json; d=json.load(open('redis-dryrun.json')); d['actions']['FETCH']=d['actions']['LINK']; json.dump(d, open('redis-plan-full.json','w'))"
    "$PROJECT_ROOT/runtime/windows/python/python.exe" \
      "$SCRIPT_DIR/assemble_conda_env.py" --plan redis-plan-full.json \
      --prefix "$LINUX_RT/redis" --cache "$LINUX_RT/conda-pkgs"
  fi
fi

# ── 7. 后端 Linux 依赖 wheel（跨平台 pip，manylinux2014）────────────
# 清单：backend/requirements-linux.txt（= requirements.txt 去 pywin32）。
SP_DIR="$LINUX_RT/python/lib/python3.11/site-packages"
if [[ ! -d "$SP_DIR/fastapi" ]]; then
  echo "== backend Linux wheels"
  "$PROJECT_ROOT/runtime/windows/python/python.exe" -m pip install \
    --no-cache-dir --target "$SP_DIR" \
    --platform manylinux2014_x86_64 --python-version 3.11 \
    --only-binary=:all: \
    -r "$PROJECT_ROOT/backend/requirements-linux.txt"
fi

echo ""
echo "runtime/linux ready:"
du -sh "$LINUX_RT"/* 2>/dev/null
echo ""
echo "下一步：把整个工程（含 runtime/linux）拷到 Linux 构建机，"
echo "依次跑 bash scripts/build.sh → bash scripts/package.sh。"
