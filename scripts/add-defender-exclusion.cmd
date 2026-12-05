@echo off
rem Add project frp dir to Windows Defender exclusions. frpc is commonly
rem false-flagged as PUA:Win32/FRProxy and blocked from starting.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0add-defender-exclusion.ps1"
