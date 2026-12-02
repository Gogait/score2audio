@echo off
chcp 936 >nul
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONIOENCODING=utf-8"
if not exist ".venv\Scripts\pythonw.exe" (
    echo.
    echo   找不到运行环境 .venv^，请先按 README.md 装一次
    echo.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m gui
