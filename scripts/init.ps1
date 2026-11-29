param(
    [int]$DbPort = 15432,
    [string]$DbName = "erlunyanbao",
    [string]$DbUser = "RurallandContractExtension",
    [string]$DbPassword = "RurallandContractExtension",
    [string]$SchemaSourceHost = "127.0.0.1",
    [int]$SchemaSourcePort = 5432,
    [string]$SchemaSourceDbName = "erlunyanbao",
    [string]$SchemaSourceUser = "RurallandContractExtension",
    [string]$SchemaSourcePassword = "RurallandContractExtension",
    [string]$SchemaName = "public",
    [switch]$ImportSchemaFromSource,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $projectRoot "runtime"
$stateDir = Join-Path $runtimeRoot ".state"
$installMarker = Join-Path $stateDir "installed.json"
$initMarker = Join-Path $stateDir "initialized.json"
$runtimeEnvFile = Join-Path $stateDir "runtime.env"
$pgBin = Join-Path $runtimeRoot "windows\postgresql\bin"
$psql = Join-Path $pgBin "psql.exe"
$pgDump = Join-Path $pgBin "pg_dump.exe"
$logDir = Join-Path $runtimeRoot "logs"
$backendPath = Join-Path $projectRoot "backend"
$portablePython = Join-Path $runtimeRoot "windows\python\python.exe"
$sqlInitFile = Join-Path $PSScriptRoot "sql\init-postgis-schema.sql"
function Get-PythonExecutable {
    if (Test-Path $portablePython) {
        return $portablePython
    }
    return $null
}

function Test-BackendPythonDependencies([string]$PythonExe) {
    & $PythonExe "-c" "import fastapi, sqlalchemy, psycopg, pydantic_settings, fiona, redis" *> $null
    return $LASTEXITCODE -eq 0
}

function Ensure-BackendPythonEnvironment {
    $pythonExe = Get-PythonExecutable
    if ([string]::IsNullOrWhiteSpace($pythonExe) -or -not (Test-Path $pythonExe)) {
        throw "Python not found. Put portable Python under runtime\windows\python."
    }

    if (Test-BackendPythonDependencies $pythonExe) {
        return $pythonExe
    }

    throw "Backend Python dependencies are missing in runtime\windows\python. Install backend\requirements.txt into the bundled runtime Python before deployment."
}

function Invoke-PsqlScalar(
    [string]$HostName,
    [int]$Port,
    [string]$Database,
    [string]$User,
    [string]$Password,
    [string]$Sql
) {
    $previousPassword = $env:PGPASSWORD
    $env:PGPASSWORD = $Password
    try {
        $result = & $psql "-h" $HostName "-p" "$Port" "-U" $User "-d" $Database "-tAc" $Sql
        if ($LASTEXITCODE -ne 0) {
            return $null
        }
        return (($result | Out-String).Trim())
    } finally {
        $env:PGPASSWORD = $previousPassword
    }
}

function Test-DatabaseAvailable(
    [string]$HostName,
    [int]$Port,
    [string]$Database,
    [string]$User,
    [string]$Password
) {
    $value = Invoke-PsqlScalar $HostName $Port $Database $User $Password "SELECT 1"
    return $value -eq "1"
}

function Get-UserTableCount(
    [string]$HostName,
    [int]$Port,
    [string]$Database,
    [string]$User,
    [string]$Password,
    [string]$Schema
) {
    $schemaLiteral = $Schema.Replace("'", "''")
    $sql = @"
SELECT count(*)
FROM information_schema.tables
WHERE table_schema = '$schemaLiteral'
  AND table_type = 'BASE TABLE'
  AND table_name NOT IN ('spatial_ref_sys');
"@
    $value = Invoke-PsqlScalar $HostName $Port $Database $User $Password $sql
    if ([string]::IsNullOrWhiteSpace($value)) {
        return 0
    }
    return [int]$value
}

function Import-PublicSchemaFromExistingDatabase(
    [string]$SourceHost,
    [int]$SourcePort,
    [string]$SourceDatabase,
    [string]$SourceUser,
    [string]$SourcePassword,
    [string]$TargetHost,
    [int]$TargetPort,
    [string]$TargetDatabase,
    [string]$TargetUser,
    [string]$TargetPassword,
    [string]$Schema
) {
    if ($SourceHost -eq $TargetHost -and $SourcePort -eq $TargetPort -and $SourceDatabase -eq $TargetDatabase) {
        Write-Host "Schema source and target are the same database. Schema import skipped."
        return
    }

    if (-not (Test-DatabaseAvailable $SourceHost $SourcePort $SourceDatabase $SourceUser $SourcePassword)) {
        Write-Host "Schema source database is not available: ${SourceHost}:$SourcePort/$SourceDatabase. Schema import skipped."
        return
    }

    $targetTableCount = Get-UserTableCount $TargetHost $TargetPort $TargetDatabase $TargetUser $TargetPassword $Schema
    if ($targetTableCount -gt 0) {
        Write-Host "Target schema $Schema already has $targetTableCount user table(s). Schema import skipped."
        return
    }

    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $dumpFile = Join-Path $logDir "schema-$Schema.sql"

    Write-Host "Importing table structure from ${SourceHost}:$SourcePort/$SourceDatabase schema $Schema..."
    $previousPassword = $env:PGPASSWORD
    try {
        $env:PGPASSWORD = $SourcePassword
        & $pgDump "-h" $SourceHost "-p" "$SourcePort" "-U" $SourceUser "-d" $SourceDatabase "--schema-only" "--schema=$Schema" "--no-owner" "--no-privileges" "--file=$dumpFile"
        if ($LASTEXITCODE -ne 0) {
            throw "pg_dump failed when exporting schema from ${SourceHost}:$SourcePort/$SourceDatabase"
        }

        $env:PGPASSWORD = $TargetPassword
        & $psql "-h" $TargetHost "-p" "$TargetPort" "-U" $TargetUser "-d" $TargetDatabase "-v" "ON_ERROR_STOP=1" "-f" $dumpFile
        if ($LASTEXITCODE -ne 0) {
            throw "psql failed when importing schema into ${TargetHost}:$TargetPort/$TargetDatabase"
        }
    } finally {
        $env:PGPASSWORD = $previousPassword
    }

    Write-Host "Schema imported into ${TargetHost}:$TargetPort/$TargetDatabase."
}

function Invoke-SqlFileIfExists(
    [string]$FilePath,
    [string]$TargetHost,
    [int]$TargetPort,
    [string]$TargetDatabase,
    [string]$TargetUser,
    [string]$TargetPassword
) {
    if (-not (Test-Path $FilePath)) {
        return
    }

    $existingFeatureTable = Invoke-PsqlScalar `
        -HostName $TargetHost `
        -Port $TargetPort `
        -Database $TargetDatabase `
        -User $TargetUser `
        -Password $TargetPassword `
        -Sql "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'cbdkxx'"
    if ($existingFeatureTable -ne "0") {
        Write-Host "PostGIS schema initialization skipped; public.cbdkxx already exists."
        return
    }

    Write-Host "Running SQL initialization file: $FilePath"
    $previousPassword = $env:PGPASSWORD
    $env:PGPASSWORD = $TargetPassword
    try {
        & $psql "-h" $TargetHost "-p" "$TargetPort" "-U" $TargetUser "-d" $TargetDatabase "-v" "ON_ERROR_STOP=1" "-f" $FilePath
        if ($LASTEXITCODE -ne 0) {
            throw "SQL initialization failed: $FilePath"
        }
    } finally {
        $env:PGPASSWORD = $previousPassword
    }
}

function Write-RuntimeEnv(
    [string]$Path,
    [string]$DatabaseHost,
    [int]$DatabasePort,
    [string]$DatabaseName,
    [string]$DatabaseUser,
    [string]$DatabasePassword,
    [string]$RedisHost,
    [int]$RedisPort,
    [int]$RedisDb,
    [string]$RedisKeyPrefix,
    [string]$GeoServerUrl,
    [string]$BackendUrl,
    [string]$FrontendUrl,
    [string]$TargetSrid = ""
) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Path) | Out-Null
    $lines = @(
        "DATABASE_HOST=$DatabaseHost",
        "DATABASE_PORT=$DatabasePort",
        "DATABASE_NAME=$DatabaseName",
        "DATABASE_USER=$DatabaseUser",
        "DATABASE_PASSWORD=$DatabasePassword",
        "REDIS_HOST=$RedisHost",
        "REDIS_PORT=$RedisPort",
        "REDIS_DB=$RedisDb",
        "REDIS_KEY_PREFIX=$RedisKeyPrefix",
        "REDIS_SOCKET_TIMEOUT_SECONDS=2",
        "GEOSERVER_PORT=8080",
        "GEOSERVER_URL=$GeoServerUrl",
        "BACKEND_HOST=0.0.0.0",
        "BACKEND_PORT=8000",
        "BACKEND_URL=$BackendUrl",
        "FRONTEND_HOST=127.0.0.1",
        "FRONTEND_PORT=5173",
        "FRONTEND_URL=$FrontendUrl"
    )
    # TARGET_SRID 供 start-geoserver.ps1 等消费者读取图层发布带号（缺省 4527）
    if ($TargetSrid) { $lines += "TARGET_SRID=$TargetSrid" }
    $lines | Set-Content -Path $Path -Encoding UTF8
}

if (-not (Test-Path $installMarker)) {
    throw "Install marker was not found. Run: powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1"
}

if ((Test-Path $initMarker) -and (-not $Force)) {
    Write-Host "Init marker already exists: $initMarker"
    Write-Host "Use -Force to re-run initialization and refresh the marker."
    exit 0
}

$pgDataDir = Join-Path $runtimeRoot "data\pgdata"

if (Test-Path $runtimeEnvFile) {
    $existingEnv = @{}
    Get-Content $runtimeEnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $existingEnv[$parts[0]] = $parts[1]
        }
    }
    if ($existingEnv.ContainsKey("DATABASE_PASSWORD")) {
        $DbPassword = $existingEnv["DATABASE_PASSWORD"]
    }
    if ($existingEnv.ContainsKey("DATABASE_USER")) {
        $DbUser = $existingEnv["DATABASE_USER"]
    }
    if ($existingEnv.ContainsKey("DATABASE_NAME")) {
        $DbName = $existingEnv["DATABASE_NAME"]
    }
    if ($existingEnv.ContainsKey("DATABASE_PORT")) {
        $DbPort = [int]$existingEnv["DATABASE_PORT"]
    }
}

$needsPasswordRotation = $false
if ($DbPassword -eq "RurallandContractExtension" -and (Test-Path (Join-Path $pgDataDir "PG_VERSION"))) {
    $needsPasswordRotation = $true
}

& (Join-Path $PSScriptRoot "start-postgres.ps1") `
    -Port $DbPort `
    -DbName $DbName `
    -DbUser $DbUser `
    -DbPassword $DbPassword `
    -NonInteractive

& (Join-Path $PSScriptRoot "start-redis.ps1") -Port 16379 -NonInteractive

$effectiveDbPort = if ($env:DATABASE_PORT) { [int]$env:DATABASE_PORT } else { $DbPort }
$effectiveDbName = if ($env:DATABASE_NAME) { $env:DATABASE_NAME } else { $DbName }
$effectiveDbUser = if ($env:DATABASE_USER) { $env:DATABASE_USER } else { $DbUser }
$effectiveDbPassword = if ($env:DATABASE_PASSWORD) { $env:DATABASE_PASSWORD } else { $DbPassword }

if ($needsPasswordRotation) {
    Write-Host "Database password is still the default value. Rotating to a random password (data preserved)..."

    # ⛔ 只用字母数字（同 start-postgres.ps1::New-RandomPassword 的口径）：
    # 特殊字符会被连接 URI 等字面量拼接方打碎。
    $chars = "ABCDEFGHKMNPQRSTUVWXYZabcdefghkmnpqrstuvwxyz23456789"
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 24
    $random.GetBytes($bytes)
    $newPassword = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })

    $escapedPassword = $newPassword.Replace("'", "''")
    $env:PGPASSWORD = $effectiveDbPassword
    & $psql "-h" "127.0.0.1" "-p" "$effectiveDbPort" "-U" $effectiveDbUser "-d" $effectiveDbName "-c" "ALTER ROLE `"$effectiveDbUser`" PASSWORD '$escapedPassword'"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to rotate database password."
    }

    $effectiveDbPassword = $newPassword
    $env:DATABASE_PASSWORD = $newPassword
    Write-Host "Password rotated. New password stored in runtime/.state/runtime.env"
}

if ($ImportSchemaFromSource) {
    Import-PublicSchemaFromExistingDatabase `
        -SourceHost $SchemaSourceHost `
        -SourcePort $SchemaSourcePort `
        -SourceDatabase $SchemaSourceDbName `
        -SourceUser $SchemaSourceUser `
        -SourcePassword $SchemaSourcePassword `
        -TargetHost "127.0.0.1" `
        -TargetPort $effectiveDbPort `
        -TargetDatabase $effectiveDbName `
        -TargetUser $effectiveDbUser `
        -TargetPassword $effectiveDbPassword `
        -Schema $SchemaName
}

Invoke-SqlFileIfExists `
    -FilePath $sqlInitFile `
    -TargetHost "127.0.0.1" `
    -TargetPort $effectiveDbPort `
    -TargetDatabase $effectiveDbName `
    -TargetUser $effectiveDbUser `
    -TargetPassword $effectiveDbPassword

# ── JWT 密钥兜底（安全审计 H1 同款检查）──
# installed.json 存在但 backend\.env 缺 JWT_SECRET_KEY（或仍为公开默认值）时，
# 后端 config.py 会 fail-fast 拒绝启动。这里缺则补一个随机密钥，不再依赖 install.ps1。
$jwtEnvFile = Join-Path $backendPath ".env"
$jwtSentinel = "replace-this-in-production"
$jwtExisting = Select-String -Path $jwtEnvFile -Pattern '^\s*JWT_SECRET_KEY\s*=\s*(.+?)\s*$' -ErrorAction SilentlyContinue | Select-Object -First 1
$jwtNeedGenerate = $true
if ($jwtExisting -and $jwtExisting.Matches[0].Groups[1].Value -and $jwtExisting.Matches[0].Groups[1].Value -ne $jwtSentinel) {
    $jwtNeedGenerate = $false
}
if ($jwtNeedGenerate) {
    $jwtBytes = New-Object byte[] 48
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($jwtBytes) } finally { $rng.Dispose() }
    $jwtSecret = [Convert]::ToBase64String($jwtBytes)
    $jwtLines = [System.Collections.Generic.List[string]]([System.IO.File]::ReadAllLines($jwtEnvFile))
    for ($i = 0; $i -lt $jwtLines.Count; $i++) {
        if ($jwtLines[$i] -match '^\s*JWT_SECRET_KEY\s*=') { $jwtLines.RemoveAt($i); break }
    }
    $jwtLines.Add("JWT_SECRET_KEY=$jwtSecret") | Out-Null
    # ⛔ 不能用 Set-Content -Encoding UTF8：PS 5.1 会写 BOM，pydantic-settings 按
    # utf-8 读时首键名变 "\ufeffapp_name" 报 extra_forbidden。必须无 BOM UTF-8。
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($jwtEnvFile, [string[]]$jwtLines, $utf8NoBom)
    Write-Host "Generated random JWT_SECRET_KEY -> $jwtEnvFile (install marker existed but .env lacked a real secret)"
}

$pythonExe = Ensure-BackendPythonEnvironment

$previousDbHost = $env:DATABASE_HOST
$previousDbPort = $env:DATABASE_PORT
$previousDbName = $env:DATABASE_NAME
$previousDbUser = $env:DATABASE_USER
$previousDbPassword = $env:DATABASE_PASSWORD
try {
    $env:DATABASE_HOST = "127.0.0.1"
    $env:DATABASE_PORT = "$effectiveDbPort"
    $env:DATABASE_NAME = $effectiveDbName
    $env:DATABASE_USER = $effectiveDbUser
    $env:DATABASE_PASSWORD = $effectiveDbPassword

    Push-Location (Join-Path $backendPath "dist")
    try {
        & $pythonExe "-m" "app.db.bootstrap" "--schema"
        if ($LASTEXITCODE -ne 0) {
            throw "Backend database bootstrap failed."
        }
    } finally {
        Pop-Location
    }
} finally {
    $env:DATABASE_HOST = $previousDbHost
    $env:DATABASE_PORT = $previousDbPort
    $env:DATABASE_NAME = $previousDbName
    $env:DATABASE_USER = $previousDbUser
    $env:DATABASE_PASSWORD = $previousDbPassword
}

# 图层发布坐标系跟随安装时选择的目标坐标系（install.ps1 写入 backend\.env 的
# TARGET_SRID）。⛔ 不可硬编码 4527：现场选 4528 等其它 3 度带时，按 4527 发布
# 会让整层重投影偏移、地图空白、点选为空（2026-10-21 本机还原现场数据踩过）。
$layerSrs = "EPSG:4527"
$backendEnvFile = Join-Path $backendPath ".env"
$sridMatch = Select-String -Path $backendEnvFile -Pattern '^\s*TARGET_SRID\s*=\s*(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($sridMatch) { $layerSrs = "EPSG:$($sridMatch.Matches[0].Groups[1].Value)" }

& (Join-Path $PSScriptRoot "start-geoserver.ps1") `
    -DbPort $effectiveDbPort `
    -DbName $effectiveDbName `
    -DbUser $effectiveDbUser `
    -DbPassword $effectiveDbPassword `
    -LayerSrs $layerSrs `
    -RequireDefaultLayer `
    -NonInteractive

New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
Write-RuntimeEnv `
    -Path $runtimeEnvFile `
    -DatabaseHost "127.0.0.1" `
    -DatabasePort $effectiveDbPort `
    -DatabaseName $effectiveDbName `
    -DatabaseUser $effectiveDbUser `
    -DatabasePassword $effectiveDbPassword `
    -RedisHost "127.0.0.1" `
    -RedisPort 16379 `
    -RedisDb 0 `
    -RedisKeyPrefix "rlce" `
    -GeoServerUrl "http://127.0.0.1:8080/geoserver" `
    -BackendUrl "http://127.0.0.1:8000" `
    -FrontendUrl "http://127.0.0.1:5173" `
    -TargetSrid $($layerSrs -replace '^EPSG:', '')

$marker = [ordered]@{
    platform = "windows"
    initializedAt = (Get-Date).ToString("o")
    database = $effectiveDbName
    databasePort = "$effectiveDbPort"
    geoserverUrl = "http://127.0.0.1:8080/geoserver"
}

($marker | ConvertTo-Json) | Set-Content -Path $initMarker -Encoding UTF8

Write-Host "Initialization passed."
Write-Host "Marker written: $initMarker"
Write-Host "Runtime config written: $runtimeEnvFile"
Write-Host "Next step: powershell -ExecutionPolicy Bypass -File .\scripts\start-all.ps1"
