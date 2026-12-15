@echo off
rem 调试用：在控制台里打印解析到的事件，不画浮窗
cd /d "%~dp0"
python -X utf8 -m taverncompass --headless %*
pause
