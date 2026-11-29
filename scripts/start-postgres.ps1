param(
    [int]$Port = 15432,
    [string]$DbName = "erlunyanbao",
    [string]$DbUser = "RurallandContractExtension",
    [string]$DbPassword = "RurallandContractExtension",
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"

# CMD->PowerShell arg forwarding passes "%~1".."%~9"; missing args become ""
# which PowerShell binds positionally, overwriting defaults. Guard all params.
if ($Port -lt 1) { $Port = 15432 }
if ([string]::IsNullOrWhiteSpace($DbName)) { $DbName = "erlunyanbao" }
if ([string]::IsNullOrWhiteSpace($DbUser)) { $DbUser = "RurallandContractExtension" }
if ([string]::IsNullOrWhiteSpace($DbPassword)) { $DbPassword = "RurallandContractExtension" }

$projectRoot = Split-Path -Parent $PSScriptRoot

# ⛔ 安装路径必须纯 ASCII：中文路径经 GBK 控制台传给 initdb/bootstrap 子进程后
# 按 UTF8 解码失败（"invalid byte sequence for encoding \"UTF8\": 0xb6"）。
if ($projectRoot -match '[^\x00-\x7F]') {
    throw "Install path contains non-ASCII characters, PostgreSQL initdb will fail: $projectRoot`nPlease move/extract the whole system folder to an ASCII-only path, e.g. D:\RurallandContractExtension"
}
$runtimeRoot = Join-Path $projectRoot "runtime"
$pgHome = Join-Path $runtimeRoot "windows\postgresql"
$pgBin = Join-Path $pgHome "bin"
$pgData = Join-Path $runtimeRoot "data\pgdata"
$logDir = Join-Path $runtimeRoot "logs"
$pgCtl = Join-Path $pgBin "pg_ctl.exe"
$postgresExe = Join-Path $pgBin "postgres.exe"
$initDb = Join-Path $pgBin "initdb.exe"
$psql = Join-Path $pgBin "psql.exe"
$createdb = Join-Path $pgBin "createdb.exe"
$pgIsReady = Join-Path $pgBin "pg_isready.exe"
$pgLog = Join-Path $logDir "postgres.log"
$pgDirectLog = Join-Path $logDir "postgres-direct.log"
$pgHost = "127.0.0.1"

$env:PATH = "$pgBin;$env:PATH"

function Require-File([string]$Path, [string]$Message) {
    if (-not (Test-Path $Path)) {
        throw $Message
    }
}

# 控制中心（UIexe/launcher）用 CREATE_NO_WINDOW 启动本脚本且不接 stdin，
# 此时 Read-Host 会抛 "Windows PowerShell 处于非交互模式" 直接中断启动
# （2026-11-09 控制台点击「启动系统」踩过）。除显式 -NonInteractive 外，
# 再按 stdin 是否可用判定一次，凡不能交互就一律采用默认选项。
function Test-InteractiveHost {
    if ($NonInteractive) {
        return $false
    }
    try {
        if ([Console]::IsInputRedirected) {
            return $false
        }
    } catch {
        return $false
    }
    return $true
}

function Read-Choice([string]$Prompt, [string[]]$Allowed, [string]$Default) {
    if (-not (Test-InteractiveHost)) {
        Write-Host "$Prompt -> $Default (non-interactive)"
        return $Default
    }

    while ($true) {
        try {
            $answer = Read-Host $Prompt
        } catch {
            Write-Host "$Prompt -> $Default (non-interactive host)"
            return $Default
        }
        if ([string]::IsNullOrWhiteSpace($answer)) {
            $answer = $Default
        }
        if ($Allowed -contains $answer) {
            return $answer
        }
        Write-Host "Please enter: $($Allowed -join '/')"
    }
}

function ConvertTo-SqlLiteral([string]$Value) {
    return $Value.Replace("'", "''")
}

function Test-DatabaseExists([string]$Name) {
    $literal = ConvertTo-SqlLiteral $Name
    $result = & $psql "-h" "127.0.0.1" "-p" "$Port" "-U" $DbUser "-d" "postgres" "-tAc" "SELECT 1 FROM pg_database WHERE datname = '$literal'"
    $result = (($result | Out-String).Trim())
    return $result -eq "1"
}

function Test-ExtensionExists([string]$Name) {
    $literal = ConvertTo-SqlLiteral $Name
    $result = & $psql "-h" "127.0.0.1" "-p" "$Port" "-U" $DbUser "-d" $DbName "-tAc" "SELECT 1 FROM pg_extension WHERE extname = '$literal'"
    $result = (($result | Out-String).Trim())
    return $result -eq "1"
}

function New-RandomPassword {
    # ⛔ 只用字母数字：特殊字符（!#$%&* 等）会被 SQLAlchemy URI / GeoServer 数据源
    # XML 等下游按字面量拼接的消费方打碎（# 当 fragment、% 当百分号编码、& 截断参数），
    # 表现为 FATAL: password authentication failed（2026-10-19 目标机 init 踩过）。
    # 24 位纯字母数字熵仍约 136 bit，足够。
    $chars = "ABCDEFGHKMNPQRSTUVWXYZabcdefghkmnpqrstuvwxyz23456789"
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 24
    $random.GetBytes($bytes)
    $password = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
    return $password
}

function Test-PortInUse([int]$PortToCheck) {
    $connection = Get-NetTCPConnection -LocalPort $PortToCheck -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    return $null -ne $connection
}

function Test-PostgresReady([int]$PortToCheck) {
    $status = Invoke-NativeStatus { & $pgIsReady "-h" $pgHost "-p" "$PortToCheck" "-U" $DbUser }
    return $status -eq 0
}

function Invoke-NativeStatus([scriptblock]$Command) {
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Command *> $null
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
}

function Get-RunningPgPort {
    $optsPath = Join-Path $pgData "postmaster.opts"
    if (-not (Test-Path $optsPath)) {
        return $null
    }

    $opts = Get-Content -Raw -Encoding ASCII $optsPath
    $match = [regex]::Match($opts, "(?:^|\s)-p\s+(\d+)")
    if ($match.Success) {
        return [int]$match.Groups[1].Value
    }
    return $null
}

Require-File $pgCtl "PostgreSQL not found: $pgCtl. Put portable PostgreSQL/PostGIS under runtime\windows\postgresql."
Require-File $postgresExe "postgres.exe not found: $postgresExe"
Require-File $initDb "initdb not found: $initDb"
Require-File $psql "psql not found: $psql"
Require-File $createdb "createdb not found: $createdb"
Require-File $pgIsReady "pg_isready not found: $pgIsReady"

# 预检：postgres.exe 必须能独立运行。initdb 自己不依赖 MSVCP140.dll（能跑起来），
# 但它 popen 调 postgres.exe -V 做版本校验；目标机缺 VC++ 2015-2022 运行库时
# postgres 加载 icuuc67.dll -> MSVCP140.dll 失败、进程无输出，initdb 报
# "no data was returned by command" + "program postgres is needed"，
# 真实原因（缺运行库）被完全掩盖（2026-11-11 部署机实踩）。这里单独预检。
$pgVersionStatus = Invoke-NativeStatus { & $postgresExe "-V" }
if ($pgVersionStatus -ne 0) {
    throw ("postgres.exe cannot run (no version output, exit code $pgVersionStatus). " +
        "Most likely the machine is missing the VC++ 2015-2022 runtime (MSVCP140.dll/VCRUNTIME140.dll). " +
        "Fix: install vc_redist.x64, or copy msvcp140*.dll / vcruntime140*.dll " +
        "from runtime\windows\python\ into runtime\windows\postgresql\bin\ and retry.")
}

New-Item -ItemType Directory -Force -Path $pgData, $logDir | Out-Null

$pgStatus = Invoke-NativeStatus { & $pgCtl "status" "-D" $pgData }
if ($pgStatus -eq 0) {
    $runningPort = Get-RunningPgPort
    if ($runningPort -and $runningPort -ne $Port) {
        Write-Host "PostgreSQL portable runtime is running on port $runningPort. Restarting on requested port $Port..."
        # ⛔ pg_ctl 在 Windows 上经 cmd /c 拉起 postmaster，不带任何控制台分离标志
        # （PG15 源码只有 CREATE_SUSPENDED）：postmaster 继承调用方控制台，关闭启动
        # 窗口（CTRL_CLOSE/Ctrl+C）会把 postgres 一起杀掉（0xC000013A，2026-11-10
        # 部署机实踩：关窗后库死、后端活着）。必须在独立隐藏控制台里跑 pg_ctl。
        # ⛔ PS 5.1 的 Start-Process -Wait 会等整个进程树：pg_ctl 起完 postmaster 后
        # 自身退出，但 cmd→postmaster 长驻 → -Wait 永不返回（2026-11-10 实锤：部署机
        # 空挂、沙箱 marker 实验卡满 120s；WaitForExit(带超时) 只等 pg_ctl 本体，
        # 实测 0.95s 返回且退出码正确）。restart=停+起，放宽到 60s。
        $restartArgs = "restart -D `"$pgData`" -l `"$pgLog`" -o `"-p $Port -h $pgHost`""
        $restartProc = Start-Process -FilePath $pgCtl -ArgumentList $restartArgs -WindowStyle Hidden -PassThru
        $pgCtlExited = $restartProc.WaitForExit(60000)
        if (-not $pgCtlExited) {
            Stop-Process -Id $restartProc.Id -Force -ErrorAction SilentlyContinue
            throw "pg_ctl restart timed out after 60s. Check $pgLog"
        }
        if ($restartProc.ExitCode -ne 0) {
            throw "Failed to restart PostgreSQL on port $Port. Check $pgLog"
        }
    } elseif ($runningPort) {
        $Port = $runningPort
    }
    Write-Host "PostgreSQL is already running."
} else {
    $isInitialized = Test-Path (Join-Path $pgData "PG_VERSION")
    if ($isInitialized -and (Test-PostgresReady $Port)) {
        Write-Host "PostgreSQL is already accepting connections on port $Port."
    } else {
    if ((Test-PortInUse $Port) -and (-not $isInitialized)) {
        Write-Host "Port $Port is already in use by another process."
        $choice = Read-Choice "Choose: 1=use existing PostgreSQL on port $Port, 2=start portable PostgreSQL on another port, 3=exit [1/2/3]" @("1", "2", "3") "2"
        if ($choice -eq "1") {
            $env:PGPASSWORD = $DbPassword
            if (-not (Test-DatabaseExists $DbName)) {
                Write-Host "Database $DbName was not found on existing PostgreSQL."
                $dbChoice = Read-Choice "Choose: 1=create default database $DbName on existing PostgreSQL, 2=use another existing database, 3=exit [1/2/3]" @("1", "2", "3") "2"
                if ($dbChoice -eq "1") {
                    & $createdb "-h" $pgHost "-p" "$Port" "-U" $DbUser $DbName
                    if ($LASTEXITCODE -ne 0) {
                        throw "Failed to create database on existing PostgreSQL: $DbName"
                    }
                } elseif ($dbChoice -eq "2") {
                    if (-not (Test-InteractiveHost)) {
                        throw "Cannot input a database name in NonInteractive mode. Use -DbName."
                    }
                    $existingDb = Read-Host "Enter existing database name"
                    if ([string]::IsNullOrWhiteSpace($existingDb) -or -not (Test-DatabaseExists $existingDb)) {
                        throw "Specified database does not exist: $existingDb"
                    }
                    $DbName = $existingDb
                } else {
                    throw "Database selection canceled."
                }
            }
            $env:DATABASE_HOST = $pgHost
            $env:DATABASE_PORT = "$Port"
            $env:DATABASE_NAME = $DbName
            $env:DATABASE_USER = $DbUser
            $env:DATABASE_PASSWORD = $DbPassword
            Write-Host "Using existing PostgreSQL: ${pgHost}:$Port/$DbName"
            return
        } elseif ($choice -eq "2") {
            if (-not (Test-InteractiveHost)) {
                $Port = 15432
            } else {
                $newPort = Read-Host "Enter PostgreSQL port for portable runtime [15432]"
                if ([string]::IsNullOrWhiteSpace($newPort)) {
                    $newPort = "15432"
                }
                $Port = [int]$newPort
            }
        } else {
            throw "PostgreSQL startup canceled."
        }
    }

    if (-not $isInitialized) {
        $choice = Read-Choice "PostgreSQL data directory is not initialized. Initialize runtime\data\pgdata? [Y/n]" @("Y", "y", "N", "n") "Y"
        if ($choice -in @("N", "n")) {
            throw "PostgreSQL initialization canceled."
        }

        $nonPlaceholderItems = @(Get-ChildItem -LiteralPath $pgData -Force | Where-Object { $_.Name -ne ".gitkeep" })
        if ($nonPlaceholderItems.Count -gt 0) {
            throw "PostgreSQL data directory is not empty and is not initialized: $pgData. Move or clean this directory before initializing."
        }
        Remove-Item -LiteralPath (Join-Path $pgData ".gitkeep") -Force -ErrorAction SilentlyContinue

        if ($DbPassword -eq "RurallandContractExtension") {
            $DbPassword = New-RandomPassword
            Write-Host "Generated random database password (stored in runtime/.state/runtime.env)"
        } else {
            Write-Host "Using provided database password."
        }

        $pwFile = Join-Path $logDir ".pgpass-init"
        Set-Content -Path $pwFile -Value $DbPassword -Encoding ASCII -NoNewline
        try {
            & $initDb "-D" $pgData "-U" $DbUser "--encoding=UTF8" "--locale=C" "--auth-host=scram-sha-256" "--auth-local=trust" "--pwfile=$pwFile"
            if ($LASTEXITCODE -ne 0) {
                throw "initdb failed for data directory: $pgData"
            }
        } finally {
            Remove-Item -LiteralPath $pwFile -Force -ErrorAction SilentlyContinue
        }

        $stateDir = Join-Path $runtimeRoot ".state"
        $runtimeEnvFile = Join-Path $stateDir "runtime.env"
        New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
        if (Test-Path $runtimeEnvFile) {
            $envContent = Get-Content $runtimeEnvFile | Where-Object { $_ -notmatch "^DATABASE_PASSWORD=" }
            $envContent + "DATABASE_PASSWORD=$DbPassword" | Set-Content -Path $runtimeEnvFile -Encoding UTF8
        } else {
            "DATABASE_PASSWORD=$DbPassword" | Set-Content -Path $runtimeEnvFile -Encoding UTF8
        }
    }

    if (Test-PortInUse $Port) {
        Write-Host "Port $Port is already in use by another process."
        $choice = Read-Choice "Choose: 1=use existing PostgreSQL on port $Port, 2=start portable PostgreSQL on another port, 3=exit [1/2/3]" @("1", "2", "3") "2"
        if ($choice -eq "1") {
            $env:PGPASSWORD = $DbPassword
            if (-not (Test-DatabaseExists $DbName)) {
                throw "Database $DbName was not found on existing PostgreSQL. Rerun with -DbName for an existing database, or free port $Port and use portable PostgreSQL."
            }
            $env:DATABASE_HOST = $pgHost
            $env:DATABASE_PORT = "$Port"
            $env:DATABASE_NAME = $DbName
            $env:DATABASE_USER = $DbUser
            $env:DATABASE_PASSWORD = $DbPassword
            Write-Host "Using existing PostgreSQL: ${pgHost}:$Port/$DbName"
            return
        } elseif ($choice -eq "2") {
            if (-not (Test-InteractiveHost)) {
                $Port = 15432
            } else {
                $newPort = Read-Host "Enter PostgreSQL port for portable runtime [15432]"
                if ([string]::IsNullOrWhiteSpace($newPort)) {
                    $newPort = "15432"
                }
                $Port = [int]$newPort
            }
            if (Test-PortInUse $Port) {
                throw "Port $Port is also in use. Choose a free port."
            }
        } else {
            throw "PostgreSQL startup canceled."
        }
    }

    # ⛔ 同上：pg_ctl 起的 postmaster 会挂在当前可见控制台上，窗口一关就被杀。
    # 用独立隐藏控制台启动，postmaster 挂在该隐藏控制台上，与启动窗口解耦。
    # ⛔ 禁用 -Wait（等进程树，postmaster 长驻 → 永卡，详见 restart 处注释）。
    # WaitForExit(30s) 只等 pg_ctl 本体（其内部默认 -w 等就绪后才退）；
    # 超时或退出码非 0 → 走直连兜底。
    $startArgs = "start -D `"$pgData`" -l `"$pgLog`" -o `"-p $Port -h $pgHost`""
    $startProc = Start-Process -FilePath $pgCtl -ArgumentList $startArgs -WindowStyle Hidden -PassThru
    $pgCtlExited = $startProc.WaitForExit(30000)
    $startOk = $pgCtlExited -and ($startProc.ExitCode -eq 0)
    if (-not $startOk) {
        if (-not $pgCtlExited) {
            Stop-Process -Id $startProc.Id -Force -ErrorAction SilentlyContinue
            Write-Host "pg_ctl start timed out after 30s. Trying direct postgres.exe startup..."
        } else {
            Write-Host "pg_ctl start failed. Trying direct postgres.exe startup..."
        }
        $pgOutLog = Join-Path $logDir "postgres-direct.out.log"
        $pgErrLog = Join-Path $logDir "postgres-direct.err.log"
        # 兜底直启同样不能挂到当前控制台（-NoNewWindow 会随窗口关闭被杀），
        # 改为独立隐藏控制台，并补上 -l 日志（pgDirectLog 之前定义了但没用上）。
        $pgProc = Start-Process -FilePath $postgresExe -ArgumentList "-D", "`"$pgData`"", "-p", "$Port", "-h", $pgHost, "-l", "`"$pgDirectLog`"" -WorkingDirectory $pgHome -WindowStyle Hidden -PassThru
        Start-Sleep -Seconds 2
        if ($pgProc.HasExited -and $pgProc.ExitCode -ne 0) {
            Write-Host "postgres.exe exited with code $($pgProc.ExitCode)"
        }
        if (-not (Test-PostgresReady $Port)) {
            throw "Failed to start PostgreSQL with data directory: $pgData. Check $pgLog and $pgErrLog"
        }
    }
    }
}

$env:PGPASSWORD = $DbPassword
for ($i = 0; $i -lt 30; $i++) {
    $readyStatus = Invoke-NativeStatus { & $pgIsReady "-h" $pgHost "-p" "$Port" "-U" $DbUser }
    if ($readyStatus -eq 0) { break }
    Start-Sleep -Seconds 1
}

& $pgIsReady "-h" $pgHost "-p" "$Port" "-U" $DbUser
if ($LASTEXITCODE -ne 0) {
    throw "PostgreSQL startup timed out. Check $pgLog"
}

if (-not (Test-DatabaseExists $DbName)) {
    Write-Host "Database not found: $DbName"
    $choice = Read-Choice "Choose: 1=create default database $DbName, 2=use existing database, 3=exit [1/2/3]" @("1", "2", "3") "1"
    if ($choice -eq "1") {
        & $createdb "-h" "127.0.0.1" "-p" "$Port" "-U" $DbUser $DbName
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to create database: $DbName"
        }
    } elseif ($choice -eq "2") {
        if (-not (Test-InteractiveHost)) {
            throw "Cannot input an existing database name in NonInteractive mode. Use -DbName to specify an existing database."
        }
        $existingDb = Read-Host "Enter existing database name"
        if ([string]::IsNullOrWhiteSpace($existingDb)) {
            throw "Database name cannot be empty."
        }
        if (-not (Test-DatabaseExists $existingDb)) {
            throw "Specified database does not exist: $existingDb"
        }
        $DbName = $existingDb
    } else {
        throw "Database selection canceled."
    }
}

if (-not (Test-ExtensionExists "postgis")) {
    Write-Host "Database $DbName does not have the PostGIS extension enabled."
    $choice = Read-Choice "Run CREATE EXTENSION postgis? [Y/n]" @("Y", "y", "N", "n") "Y"
    if ($choice -in @("Y", "y")) {
        & $psql "-h" "127.0.0.1" "-p" "$Port" "-U" $DbUser "-d" $DbName "-c" "CREATE EXTENSION IF NOT EXISTS postgis;"
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to enable PostGIS. Ensure runtime\windows\postgresql includes PostGIS files matching this PostgreSQL version."
        }
    } else {
        throw "Database $DbName does not have PostGIS enabled."
    }
}

if (-not (Test-ExtensionExists "postgis_topology")) {
    $choice = Read-Choice "Run CREATE EXTENSION postgis_topology? [Y/n]" @("Y", "y", "N", "n") "Y"
    if ($choice -in @("Y", "y")) {
        & $psql "-h" "127.0.0.1" "-p" "$Port" "-U" $DbUser "-d" $DbName "-c" "CREATE EXTENSION IF NOT EXISTS postgis_topology;"
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Failed to enable postgis_topology. Basic postgis is available; check PostGIS files if topology is required."
        }
    }
}

$env:DATABASE_HOST = "127.0.0.1"
$env:DATABASE_PORT = "$Port"
$env:DATABASE_NAME = $DbName
$env:DATABASE_USER = $DbUser
$env:DATABASE_PASSWORD = $DbPassword

Write-Host "PostgreSQL/PostGIS ready: 127.0.0.1:$Port/$DbName"
