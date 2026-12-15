@echo off
rem 启动酒馆罗盘浮窗（无控制台窗口）。日志与数据在 %APPDATA%\TavernCompass
cd /d "%~dp0"
start "" pythonw -X utf8 -m taverncompass %*
