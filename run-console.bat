@echo off
rem 命令行用：不带参数时在控制台里打印解析到的事件，不画浮窗；带参数时照传，比如 run-console.bat --stats
cd /d "%~dp0"
set PY=python
set RT=
(set /p RT=<runtime\current) 2>nul
if defined RT if exist "runtime\%RT%\python.exe" set PY="runtime\%RT%\python.exe"
if "%~1"=="" (%PY% -X utf8 -m taverncompass --headless) else (%PY% -X utf8 -m taverncompass %*)
pause
