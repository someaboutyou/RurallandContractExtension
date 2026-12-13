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

# 已初始化的数据目录：真实密码保存在 runtime/.state/runtime.env（初始化时写入）。
# 若仍用缺省密码做健康检查，psql 认证失败会被误报成「Database not found」并进入
# 交互选择，非交互场景直接失败（2026-12-13 实锤）。因此只要默认值未被显式覆盖，
# 就优先取 runtime.env 里保存的密码。
if ($DbPassword -eq "RurallandContractExtension") {
    $savedEnvFile = Join-Path (Split-Path -Parent $PSScriptRoot) "runtime\.state\runtime.env"
    if (Test-Path -LiteralPath $savedEnvFile) {
        $savedPassword = (Get-Content -Path $savedEnvFile -ErrorAction SilentlyContinue |
            Where-Object { $_ -match '^DATABASE_PASSWORD=' } |
            Select-Object -First 1) -replace '^DATABASE_PASSWORD=', ''
        if (-not [string]::IsNullOrWhiteSpace($savedPassword)) {
            $DbPassword = $savedPassword.Trim()
        }
    }
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $projectRoot "runtime"
$pgHomeReal = Join-Path $runtimeRoot "windows\postgresql"

# ── PostgreSQL 运行目录的 ASCII 别名 ────────────────────────────────────────
# initdb 的 post-bootstrap 子进程会把 share 目录（...\postgresql\share）路径写进
# bootstrap 输入流；该路径含中文（如 D:\迅雷下载\...）时按 UTF8 解码失败，报
# "invalid byte sequence for encoding \"UTF8\": 0xb2" 并回滚刚建好的 pgdata。
# 数据目录本身可以含中文（实测无影响），只有 bin/share 所在路径必须是 ASCII。
# 因此给 runtime\windows\postgresql 建一个 ASCII 目录联接（junction），之后所有
# PostgreSQL 可执行文件都从别名路径调用；别名创建失败才提示用户换纯英文路径。
function Test-AsciiPath([string]$Path) {
    return ($Path -notmatch '[^\x00-\x7F]')
}

function Get-PgAsciiHome([string]$Target) {
    if (Test-AsciiPath $Target) {
        return $Target
    }

    # 1) NTFS 8.3 短路径：卷上已生成短名时直接可用，不额外产生目录。
    try {
        $shortPath = (New-Object -ComObject Scripting.FileSystemObject).GetFolder($Target).ShortPath
        if ($shortPath -and (Test-AsciiPath $shortPath) -and
            (Test-Path -LiteralPath (Join-Path $shortPath "bin\initdb.exe"))) {
            return $shortPath
        }
    } catch { }

    # 2) 在纯 ASCII 的公共目录下建 junction 指向真实 PostgreSQL 目录。
    #    用真实路径的哈希做名字，同一份安装重复启动时复用同一个联接。
    $sha1 = [System.Security.Cryptography.SHA1]::Create()
    try {
        $hashBytes = $sha1.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($Target.ToLowerInvariant()))
    } finally {
        $sha1.Dispose()
    }
    $hash = -join ($hashBytes[0..7] | ForEach-Object { $_.ToString("x2") })

    # ProgramData / Public 通常是 C:\ProgramData、C:\Users\Public（纯 ASCII）且
    # 普通用户可建子目录；TEMP 等放在后面兜底。
    $candidates = @(
        $env:ProgramData,
        $env:PUBLIC,
        $env:LOCALAPPDATA,
        $env:TEMP,
        (Join-Path $env:SystemRoot "Temp")
    )
    foreach ($base in $candidates) {
        if ([string]::IsNullOrWhiteSpace($base) -or -not (Test-AsciiPath $base)) {
            continue
        }
        if (-not (Test-Path -LiteralPath $base)) {
            continue
        }
        $link = Join-Path $base "RurallandContractExtension\pg-$hash"
        try {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $link) | Out-Null
            if (Test-Path -LiteralPath $link) {
                $item = Get-Item -LiteralPath $link -Force
                $existingTarget = [string](@($item.Target) | Select-Object -First 1)
                if ($item.LinkType -and $existingTarget -and
                    $existingTarget.TrimEnd('\') -ieq $Target.TrimEnd('\')) {
                    return $link
                }
                # 只清理自己建过的联接；同名普通目录一律不动，换下一个候选目录。
                if (-not $item.LinkType) {
                    continue
                }
                [System.IO.Directory]::Delete($link)
            }
            & cmd.exe /c "mklink /J `"$link`" `"$Target`"" *> $null
            if (Test-Path -LiteralPath (Join-Path $link "bin\initdb.exe")) {
                return $link
            }
        } catch { }
    }

    throw ("安装路径含非 ASCII 字符，且无法创建 ASCII 目录联接：$Target`n" +
        "PostgreSQL initdb 在中文 bin/share 路径下会失败。请把整个系统目录移动到纯英文路径" +
        "（如 D:\RurallandContractExtension）后重试。")
}

$pgHome = Get-PgAsciiHome $pgHomeReal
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
