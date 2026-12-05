# 一键把本项目 frp 目录加入 Windows Defender 排除（frp 类工具常被误报为
# PUA:Win32/FRProxy，不加排除时 frpc.exe 无法启动，CreateProcess 报 WinError 5）。
# 双击同目录 add-defender-exclusion.cmd 触发；脚本自提权（弹 UAC 确认框）。
# 目标机部署后同样需要跑一次这个脚本。

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]$identity
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -Verb RunAs `
        -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
    exit
}

$root = Split-Path -Parent $PSScriptRoot
$frp = Join-Path $root 'runtime\windows\frp'

try {
    Add-MpPreference -ExclusionPath $frp -ErrorAction Stop
    Remove-MpThreat -ErrorAction SilentlyContinue
    Write-Host ''
    Write-Host "[OK] Defender exclusion added: $frp" -ForegroundColor Green
    Write-Host 'Current exclusions:'
    (Get-MpPreference).ExclusionPath | ForEach-Object { Write-Host "  - $_" }
    Write-Host ''
    Write-Host 'frpc.exe can now start. If it was quarantined, re-copy it from the install package.'
} catch {
    Write-Host ''
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
}
Write-Host ''
Pause
