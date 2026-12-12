@echo off
cd /d "%~dp0"
"runtime\python.exe" "launch.py"
if errorlevel 1 pause
