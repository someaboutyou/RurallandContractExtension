# -*- Command: 前后端增量更新包 -*-
<#
.SYNOPSIS
    打 backend\dist（Cython .pyd）+ frontend\dist + orchestrator\dist 的增量更新包，用于已部署机器的日常升级。

.DESCRIPTION
    与整包（package.ps1，~600MB）相对的轻量通道：
    - 包内容：backend\dist + frontend\dist + orchestrator\dist + orchestrator\requirements.txt + 更新说明.txt；
    - orchestrator 的依赖目录（site-packages，~180MB）**默认不进包**：仅当
      requirements.txt 有变更时加 -IncludeOrchestratorDeps 携带（目标机整目录替换）；
    - 不含 runtime（PG/GeoServer/JDK/Python）、不含 backend\.env / storage / runtime\data，
      所以覆盖解压**不可能**碰到现场数据、授权与密钥；
    - 数据库结构升级不需要手工操作：目标机重启后端时 lifespan 的 bootstrap
      （create_all + upgrade_schema + sequences + seed 缺则补）自动完成；
    - 若 scripts\ 下的启动脚本也有改动，请改发整包（本包不带 scripts）——
      ⛔ 特别注意 orchestrator 的部署布局启动逻辑在 start-all.ps1 /
      start-orchestrator.cmd 里，目标机若还是旧版启动脚本（只认 .venv），
      新 orchestrator\dist 不会被拉起。

.PARAMETER Version
    版本号，默认 0.1.0。

.PARAMETER OutputDir
    zip 输出目录，默认 dist\。

.PARAMETER SkipBuild
    跳过 build（frontend\dist 与 backend\dist 已是最新时用）。

.PARAMETER IncludeOrchestratorDeps
    携带 orchestrator\site-packages（依赖整体替换包，~180MB；仅 requirements.txt
    变更后第一次更新时用，之后不用再带）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\package-update.cmd
    powershell -ExecutionPolicy Bypass -File .\scripts\package-update.ps1 -SkipBuild
    powershell -ExecutionPolicy Bypass -File .\scripts\package-update.ps1 -SkipBuild -IncludeOrchestratorDeps
#>
param(
    [string]$Version = "0.1.0",
    [string]$OutputDir,
    [switch]$SkipBuild,
    [switch]$IncludeOrchestratorDeps
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$projectName = (Split-Path -Leaf $projectRoot)
# ⛔ 文件名带时分（同整包口径）：同日多包同名曾在目标机拷错包（2026-10-18 事故）
$dateSuffix = (Get-Date).ToString("yyyyMMdd-HHmm")
$outputName = "update-${projectName}-v${Version}-${dateSuffix}"

if (-not $OutputDir) {
    $OutputDir = Join-Path $projectRoot "dist"
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

# ── Build ───────────────────────────────────────────────────────────
if (-not $SkipBuild) {
    Write-Host "=== Running build (frontend + backend) ==="
    & (Join-Path $PSScriptRoot "build.ps1")
    if ($LASTEXITCODE -ne 0) {
        throw "Build failed."
    }
    Write-Host ""
} else {
    Write-Host "Skipping build (-SkipBuild). Using existing dist artifacts."
}

$backendDist = Join-Path $projectRoot "backend\dist"
$frontendDist = Join-Path $projectRoot "frontend\dist"
if (-not (Test-Path (Join-Path $backendDist "app"))) {
    throw "backend\dist\app not found. Run build first (or drop -SkipBuild)."
}
if (-not (Test-Path (Join-Path $frontendDist "index.html"))) {
    throw "frontend\dist\index.html not found. Run build first (or drop -SkipBuild)."
}

# ── Collect to temp ────────────────────────────────────────────────
$tempDir = Join-Path ([System.IO.Path]::GetTempPath()) "pkg-update-${projectName}"
if (Test-Path $tempDir) {
    Remove-Item -Recurse -Force -LiteralPath $tempDir
}
New-Item -ItemType Directory -Force -Path (Join-Path $tempDir "backend\dist") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $tempDir "frontend\dist") | Out-Null

robocopy $backendDist (Join-Path $tempDir "backend\dist") /E /NFL /NDL /NJH /NJS /NODCOPY
if ($LASTEXITCODE -ge 8) { throw "robocopy backend\dist failed: $LASTEXITCODE" }
robocopy $frontendDist (Join-Path $tempDir "frontend\dist") /E /NFL /NDL /NJH /NJS /NODCOPY
if ($LASTEXITCODE -ge 8) { throw "robocopy frontend\dist failed: $LASTEXITCODE" }

# ── Orchestrator（dist 常态携带；site-packages 仅 -IncludeOrchestratorDeps）──
$orchDir = Join-Path $projectRoot "orchestrator"
if (Test-Path (Join-Path $orchDir "app")) {
    $orchDist = Join-Path $orchDir "dist"
    if (-not (Test-Path (Join-Path $orchDist "app"))) {
        throw "orchestrator\dist\app not found. Run build first (build.ps1 compiles orchestrator)."
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $tempDir "orchestrator") | Out-Null
    robocopy $orchDist (Join-Path $tempDir "orchestrator\dist") /E /NFL /NDL /NJH /NJS /NODCOPY
    if ($LASTEXITCODE -ge 8) { throw "robocopy orchestrator\dist failed: $LASTEXITCODE" }

    $orchReq = Join-Path $orchDir "requirements.txt"
    if (Test-Path $orchReq) {
        Copy-Item -LiteralPath $orchReq -Destination (Join-Path $tempDir "orchestrator\requirements.txt") -Force
    }

    if ($IncludeOrchestratorDeps) {
        $orchSp = Join-Path $orchDir "site-packages"
        if (-not (Test-Path (Join-Path $orchSp "agentscope"))) {
            throw "orchestrator\site-packages\agentscope not found. Run build first (build.ps1 installs orchestrator deps)."
        }
        robocopy $orchSp (Join-Path $tempDir "orchestrator\site-packages") /E /NFL /NDL /NJH /NJS /NODCOPY
        if ($LASTEXITCODE -ge 8) { throw "robocopy orchestrator\site-packages failed: $LASTEXITCODE" }

        # 去源码：与整包同一道工序（.py → .pyc sourceless），只对 temp 副本执行
        $devPython = Join-Path $projectRoot "runtime\windows\python\python.exe"
        $stripScript = Join-Path $PSScriptRoot "strip_python_sources.py"
        if (-not (Test-Path $devPython)) {
            throw "runtime\windows\python\python.exe not found. Cannot strip orchestrator site-packages."
        }
        & $devPython $stripScript (Join-Path $tempDir "orchestrator\site-packages")
        if ($LASTEXITCODE -ne 0) {
            throw "strip_python_sources.py failed for orchestrator site-packages with exit code $LASTEXITCODE"
        }
        Write-Host "Orchestrator site-packages stripped: .py sources converted to .pyc (sourceless)."
    } else {
        Write-Host "Orchestrator dist included; site-packages NOT included (use -IncludeOrchestratorDeps when requirements.txt changed)."
    }
} else {
    Write-Host "No orchestrator in project; skipping orchestrator from update package."
}

# ⛔ 这里**不能**删 .py：backend\dist 里有 15 个 setup_cython 有意保留的合法
# 运行时模块（app\main.py、app\db\bootstrap.py、data_import 包等，无对应 .pyd），
# 删了它们后端直接 ImportError（2026-11-10 实测踩过：首版脚本删了 .py 导致包残缺）。
# 与整包口径一致：backend\dist 原样进包。只清 __pycache__。
Get-ChildItem -Path $tempDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# ── 更新说明 ────────────────────────────────────────────────────────
$orchDepsLine = if ($IncludeOrchestratorDeps) {
    "本包【携带】orchestrator\site-packages（依赖整体替换）。"
} else {
    "本包【不带】orchestrator\site-packages（依赖未变，无需替换）。"
}
$readme = @"
${projectName} 增量更新包 v${Version}（${dateSuffix}）

包内容：backend\dist（编译后端）+ frontend\dist（前端构建产物）+ orchestrator\dist（AI 编排服务，编译 .pyd），
不含 runtime / 数据 / 授权。$orchDepsLine

目标机更新步骤（已安装机器）：
  1. 停后端服务（8000 端口进程）与 AI 编排服务（8010 端口进程，或跑 scripts\stop-all.ps1）。
     前端由后端直接 serve，无需单独停；PG / GeoServer / Redis 不受本包影响，可以不停。
  2. 解压本 zip，逐目录整体覆盖到安装目录（⛔ 先备份原目录，改名加时间戳即可）：
     - backend\dist        → <安装目录>\backend\dist
     - frontend\dist       → <安装目录>\frontend\dist
     - orchestrator\dist   → <安装目录>\orchestrator\dist
$(if ($IncludeOrchestratorDeps) {
"     - orchestrator\site-packages → <安装目录>\orchestrator\site-packages
       ⛔ site-packages 必须【整目录替换】：先删除原目录再拷入，直接覆盖会残留被移除的旧依赖。"
})
  3. 启动服务（scripts\start-all.cmd 或 start-all.ps1）。
     数据库结构变更会在启动时自动迁移，无需手工执行 SQL。
  4. 浏览器 Ctrl+F5 强刷一次（前端文件名带 hash，普通刷新可能用旧缓存）。

注意：
  - 本包不带 scripts\。若启动脚本也有改动，请改发整包（scripts\package.cmd）。
    ⛔ orchestrator 的启动逻辑在 start-all.ps1 / start-orchestrator.cmd 里：
    目标机若还是旧版启动脚本（只认 orchestrator\.venv），本包的 orchestrator\dist
    不会被拉起——那种情况必须先发整包升级 scripts，再走增量包。
  - 手机端如需同步前端，请在打包机上执行：
    runtime\windows\python\python.exe scripts\publish_web_update.py --notes "增量更新 v${Version}"
"@
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $tempDir "更新说明.txt"), $readme, $utf8NoBom)

# ── Package ────────────────────────────────────────────────────────
$zipPath = Join-Path $OutputDir "${outputName}.zip"
Write-Host "Creating archive: $zipPath"
Compress-Archive -Path "$tempDir\*" -DestinationPath $zipPath -Force
Remove-Item -Recurse -Force -LiteralPath $tempDir

Write-Host ""
Write-Host "Update package created: $zipPath"
Write-Host "Size: $([math]::Round((Get-Item $zipPath).Length / 1MB, 1)) MB"
Write-Host ""
Write-Host "Target machine steps: see 更新说明.txt inside the zip."
