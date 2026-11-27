@echo off
rem AI orchestrator sidecar (AgentScope, port 8010)
rem Layouts:
rem   dev:    orchestrator\.venv + app sources (orchestrator\app)
rem   deploy: orchestrator\dist (compiled .pyd) + orchestrator\site-packages
rem           (PYTHONPATH-based, relocatable; uses bundled runtime python)
cd /d "%~dp0.."
if exist orchestrator\.venv\Scripts\python.exe goto devmode
if not exist orchestrator\dist\app\main.py goto missing
if not exist orchestrator\site-packages\agentscope goto missing
if not exist runtime\windows\python\python.exe goto missing
title AI Orchestrator :8010
echo [start-orchestrator] deploy layout mode, starting on http://127.0.0.1:8010 ...
set "PYTHONPATH=%CD%\orchestrator\site-packages"
set "PYTHONNOUSERSITE=1"
runtime\windows\python\python.exe -m uvicorn app.main:app --app-dir orchestrator\dist --host 127.0.0.1 --port 8010
pause
exit /b 0
:devmode
title AI Orchestrator :8010
echo [start-orchestrator] dev venv mode, starting on http://127.0.0.1:8010 ...
orchestrator\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir orchestrator --host 127.0.0.1 --port 8010
pause
exit /b 0
:missing
echo [start-orchestrator] orchestrator runtime not found. Either:
echo   - dev machine: create venv (uv venv --python 3.11 orchestrator/.venv) then
echo     uv pip install --python orchestrator/.venv/Scripts/python.exe -r orchestrator/requirements.txt
echo   - deploy machine: orchestrator\dist or orchestrator\site-packages missing (rebuild package).
pause
exit /b 1
