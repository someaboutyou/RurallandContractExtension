param(
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $projectRoot "runtime"
$stateDir = Join-Path $runtimeRoot ".state"
$installMarker = Join-Path $stateDir "installed.json"
$initMarker = Join-Path $stateDir "initialized.json"
$runtimeEnvFile = Join-Path $stateDir "runtime.env"
$backendScript = Join-Path $PSScriptRoot "start-backend.ps1"

$dbHost = "127.0.0.1"
$dbPort = "15432"
$dbName = "erlunyanbao"
$dbUser = "RurallandContractExtension"
$dbPassword = "RurallandContractExtension"

function Test-SpatialSchemaReady {
    # 「清空数据」会重建 pgdata，空间表要等后端 bootstrap 才建出来。GeoServer 若在
    # 空库上启动会跳过全部图层发布（地图空白），所以启动后要再补一次发布。
    $psqlExe = Join-Path $runtimeRoot "windows\postgresql\bin\psql.exe"
    if (-not (Test-Path $psqlExe)) {
        return $true
    }
    $previousPassword = $env:PGPASSWORD
    $env:PGPASSWORD = $dbPassword
    try {
        $result = & $psqlExe "-h" $dbHost "-p" "$dbPort" "-U" $dbUser "-d" $dbName "-tAc" "SELECT to_regclass('public.survey_dk_result') IS NOT NULL" 2>$null
        return (($result | Out-String).Trim()) -eq "t"
    } catch {
        return $false
    } finally {
        $env:PGPASSWORD = $previousPassword
    }
}

function Import-RuntimeEnv([string]$Path) {
    if (-not (Test-Path $Path)) {
        return
    }
    foreach ($line in Get-Content -Path $Path) {
        if ([string]::IsNullOrWhiteSpace($line) -or $line.TrimStart().StartsWith("#")) {
            continue
        }
        $parts = $line.Split("=", 2)
        if ($parts.Count -eq 2) {
            [Environment]::SetEnvironmentVariable($parts[0], $parts[1], "Process")
        }
    }
}

if (-not (Test-Path $installMarker)) {
    Write-Host "System is not installed yet. Running install..."
    & (Join-Path $PSScriptRoot "install.ps1")
    if (-not (Test-Path $installMarker)) {
        throw "Install did not complete. Marker was not created: $installMarker"
    }
}

if (-not (Test-Path $initMarker)) {
    Write-Host "System is installed but not initialized yet. Running init..."
    & (Join-Path $PSScriptRoot "init.ps1") `
        -DbPort ([int]$dbPort) `
        -DbName $dbName `
        -DbUser $dbUser `
        -DbPassword $dbPassword
    if (-not (Test-Path $initMarker)) {
        throw "Initialization did not complete. Marker was not created: $initMarker"
    }
}

if (-not (Test-Path $runtimeEnvFile)) {
    Write-Host "Runtime config was not found. Refreshing initialization metadata..."
    & (Join-Path $PSScriptRoot "init.ps1") `
        -DbPort ([int]$dbPort) `
        -DbName $dbName `
        -DbUser $dbUser `
        -DbPassword $dbPassword `
        -Force
    if (-not (Test-Path $runtimeEnvFile)) {
        throw "Runtime config was not created: $runtimeEnvFile"
    }
}

Import-RuntimeEnv $runtimeEnvFile
$dbHost = if ($env:DATABASE_HOST) { $env:DATABASE_HOST } else { $dbHost }
$dbPort = if ($env:DATABASE_PORT) { $env:DATABASE_PORT } else { $dbPort }
$dbName = if ($env:DATABASE_NAME) { $env:DATABASE_NAME } else { $dbName }
$dbUser = if ($env:DATABASE_USER) { $env:DATABASE_USER } else { $dbUser }
$dbPassword = if ($env:DATABASE_PASSWORD) { $env:DATABASE_PASSWORD } else { $dbPassword }

$pgDataDir = Join-Path $runtimeRoot "data\pgdata"
if ($dbPassword -eq "RurallandContractExtension" -and (Test-Path (Join-Path $pgDataDir "PG_VERSION"))) {
    Write-Host "Database password is still the default value. Re-initializing with a random password..."
    & (Join-Path $PSScriptRoot "init.ps1") `
        -DbPort ([int]$dbPort) `
        -DbName $dbName `
        -DbUser $dbUser `
        -DbPassword $dbPassword `
        -Force
    if (-not (Test-Path $runtimeEnvFile)) {
        throw "Re-initialization failed. Runtime config was not created."
    }
    Import-RuntimeEnv $runtimeEnvFile
    $dbHost = if ($env:DATABASE_HOST) { $env:DATABASE_HOST } else { $dbHost }
    $dbPort = if ($env:DATABASE_PORT) { $env:DATABASE_PORT } else { $dbPort }
    $dbName = if ($env:DATABASE_NAME) { $env:DATABASE_NAME } else { $dbName }
    $dbUser = if ($env:DATABASE_USER) { $env:DATABASE_USER } else { $dbUser }
    $dbPassword = if ($env:DATABASE_PASSWORD) { $env:DATABASE_PASSWORD } else { $dbPassword }
}

& (Join-Path $PSScriptRoot "start-postgres.ps1") -Port ([int]$dbPort) -DbName $dbName -DbUser $dbUser -DbPassword $dbPassword -NonInteractive:$NonInteractive
$redisPort = if ($env:REDIS_PORT) { [int]$env:REDIS_PORT } else { 16379 }
& (Join-Path $PSScriptRoot "start-redis.ps1") -Port $redisPort

$dbHost = if ($env:DATABASE_HOST) { $env:DATABASE_HOST } else { $dbHost }
$dbPort = if ($env:DATABASE_PORT) { $env:DATABASE_PORT } else { $dbPort }
$dbName = if ($env:DATABASE_NAME) { $env:DATABASE_NAME } else { $dbName }
$dbUser = if ($env:DATABASE_USER) { $env:DATABASE_USER } else { $dbUser }
$dbPassword = if ($env:DATABASE_PASSWORD) { $env:DATABASE_PASSWORD } else { $dbPassword }

$spatialSchemaReady = Test-SpatialSchemaReady

& (Join-Path $PSScriptRoot "start-geoserver.ps1") `
    -DbHost $dbHost `
    -DbPort ([int]$dbPort) `
    -DbName $dbName `
    -DbUser $dbUser `
    -DbPassword $dbPassword `
    -NonInteractive:$NonInteractive

$frontendDist = Join-Path $projectRoot "frontend\dist\index.html"
if (-not (Test-Path $frontendDist)) {
    Write-Host "Frontend build not found: frontend\dist\"
    Write-Host "The backend will serve API and docs, but no frontend UI."
}

# $env:BACKEND_DIST = "1"  # Disabled: use dev mode since dist is not built
# 静默后台运行：不加 -NoExit（start-backend.ps1 内部会阻塞在 uvicorn 上），
# 窗口隐藏后用户无法误关控制台；日志仍在 runtime\logs\backend.log。
$backendArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$backendScript`"")
$backendProcess = Start-Process powershell -ArgumentList $backendArgs -WorkingDirectory $projectRoot -PassThru -WindowStyle Hidden
Set-Content -Path (Join-Path $stateDir "backend.pid") -Value $backendProcess.Id -Encoding ASCII

if (-not $spatialSchemaReady) {
    Write-Host "Spatial tables were missing when GeoServer started. Waiting for backend bootstrap..."
    for ($i = 0; $i -lt 60; $i++) {
        if (Test-SpatialSchemaReady) { break }
        Start-Sleep -Seconds 2
    }
    if (Test-SpatialSchemaReady) {
        Write-Host "Spatial schema is ready. Publishing GeoServer layers..."
        & (Join-Path $PSScriptRoot "start-geoserver.ps1") `
            -DbHost $dbHost `
            -DbPort ([int]$dbPort) `
            -DbName $dbName `
            -DbUser $dbUser `
            -DbPassword $dbPassword `
            -NonInteractive:$NonInteractive
    } else {
        Write-Host "WARNING: spatial tables are still missing; GeoServer layers were not published."
    }
}

# ── AI orchestrator sidecar (AgentScope, port 8010) ─────────────────
# Optional sidecar: skipped when neither layout is present (frontend AI
# copilot falls back to direct mode). Two layouts:
#   dev:    orchestrator\.venv (venv python + app sources)
#   deploy: orchestrator\dist (compiled .pyd) + orchestrator\site-packages
#           (relocatable pip --target deps, run by bundled runtime python)
# Started like the backend (fire-and-forget), output captured to
# runtime\logs\orchestrator*.log. stop-all.ps1 stops it via orchestrator.pid
# + command-line match + port 8010 fallback.
$orchestratorVenvPython = Join-Path $projectRoot "orchestrator\.venv\Scripts\python.exe"
$orchestratorRuntimePython = Join-Path $projectRoot "runtime\windows\python\python.exe"
$orchestratorDeployMain = Join-Path $projectRoot "orchestrator\dist\app\main.py"
$orchestratorDeploySp = Join-Path $projectRoot "orchestrator\site-packages\agentscope"
$orchestratorPort = 8010
$orchestratorPython = $null
$orchestratorAppDir = $null
if (Test-Path $orchestratorVenvPython) {
    $orchestratorPython = $orchestratorVenvPython
    $orchestratorAppDir = "orchestrator"
} elseif ((Test-Path $orchestratorDeployMain) -and (Test-Path $orchestratorDeploySp) -and (Test-Path $orchestratorRuntimePython)) {
    $orchestratorPython = $orchestratorRuntimePython
    $orchestratorAppDir = "orchestrator\dist"
    # Start-Process 子进程继承当前环境：依赖从 site-packages 解析
    $env:PYTHONPATH = Join-Path $projectRoot "orchestrator\site-packages"
    $env:PYTHONNOUSERSITE = "1"
}
$orchestratorListening = @(Get-NetTCPConnection -LocalPort $orchestratorPort -State Listen -ErrorAction SilentlyContinue).Count -gt 0
if (-not $orchestratorPython) {
    Write-Host "Orchestrator runtime not found (no venv / no deploy layout), AI copilot falls back to direct mode."
} elseif ($orchestratorListening) {
    Write-Host "AI orchestrator already listening on port $orchestratorPort, skipping start."
    $orchestratorListening = $true
} else {
    New-Item -ItemType Directory -Force -Path (Join-Path $runtimeRoot "logs") | Out-Null
    $orchestratorArgs = @("-m", "uvicorn", "app.main:app", "--app-dir", $orchestratorAppDir, "--host", "127.0.0.1", "--port", "$orchestratorPort")
    # NoNewWindow (not WindowStyle Hidden): PS 5.1 forbids combining WindowStyle
    # with output redirection; the child inherits the (hidden) parent console.
    $orchestratorProcess = Start-Process -FilePath $orchestratorPython -ArgumentList $orchestratorArgs `
        -WorkingDirectory $projectRoot -NoNewWindow -PassThru `
        -RedirectStandardOutput (Join-Path $runtimeRoot "logs\orchestrator.log") `
        -RedirectStandardError (Join-Path $runtimeRoot "logs\orchestrator.err.log")
    Set-Content -Path (Join-Path $stateDir "orchestrator.pid") -Value $orchestratorProcess.Id -Encoding ASCII
    # Brief probe just to report status; a slow first import is not fatal.
    for ($i = 0; $i -lt 10; $i++) {
        if (@(Get-NetTCPConnection -LocalPort $orchestratorPort -State Listen -ErrorAction SilentlyContinue).Count -gt 0) { break }
        Start-Sleep -Seconds 1
    }
    $orchestratorListening = @(Get-NetTCPConnection -LocalPort $orchestratorPort -State Listen -ErrorAction SilentlyContinue).Count -gt 0
    if (-not $orchestratorListening) {
        Write-Host "WARNING: AI orchestrator did not bind port $orchestratorPort within 10s; check runtime\logs\orchestrator.err.log"
    }
}

Write-Host ""
Write-Host "PostGIS:   127.0.0.1:$dbPort/$dbName"
Write-Host "Redis:     127.0.0.1:$redisPort"
Write-Host "GeoServer: http://127.0.0.1:8080/geoserver"
Write-Host "Backend:   http://127.0.0.1:8000"
if ($orchestratorListening) {
    Write-Host "Copilot:   http://127.0.0.1:$orchestratorPort (AI orchestrator)"
}
if (Test-Path $frontendDist) {
    Write-Host "Frontend:  http://127.0.0.1:8000 (served by backend)"
}
