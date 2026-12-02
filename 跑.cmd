@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem 项目被搬过位置时，venv 里写死的 base Python 路径会失效，先修一下
".python311\python.exe" src\portable.py >nul 2>&1

if "%~1"=="" goto usage

set "IN=%~1"
shift
set "EXTRA="
:more
if not "%~1"=="" (
  set "EXTRA=!EXTRA! %~1"
  shift
  goto more
)

for %%F in ("%IN%") do set "NAME=%%~nF"

".venv\Scripts\python.exe" src\score2audio.py "%IN%" -o "out\%NAME%" --mp3!EXTRA!
if errorlevel 1 (
  echo.
  echo 出错了，看上面的提示。
  pause
  exit /b 1
)
echo.
echo 生成完毕，在 out\ 目录下：%NAME%.mid / .wav / .mp3
pause
exit /b 0

:usage
echo 用法：把谱文件（.txt / .mid / .musicxml）拖到这个 cmd 上
echo 或者：跑.cmd examples\小星星.txt
echo 额外参数直接跟在后面，如：跑.cmd 谱.musicxml --no-dynamics
pause
exit /b 1
