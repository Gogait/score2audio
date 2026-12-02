@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem 项目被搬过位置时，venv 里写死的 base Python 路径会失效，先修一下
".python311\python.exe" src\portable.py >nul 2>&1

if "%~1"=="" goto usage

set "IN=%~1"
shift
set "TEMPO=%~1"
if not "%TEMPO%"=="" shift
rem 第三个及以后的参数原样传给 omr.py（如 --xml-only）
set "EXTRA="
:more
if not "%~1"=="" (
  set "EXTRA=!EXTRA! %~1"
  shift
  goto more
)

for %%F in ("%IN%") do set "NAME=%%~nF"

if "%TEMPO%"=="" (
  ".venv\Scripts\python.exe" src\omr.py "%IN%" -o "out\%NAME%" --mp3!EXTRA!
) else (
  ".venv\Scripts\python.exe" src\omr.py "%IN%" -o "out\%NAME%" --mp3 --tempo %TEMPO%!EXTRA!
)
echo.
if errorlevel 1 (
  echo 出错了，看上面的提示。
  pause
  exit /b 1
)
echo 生成完毕：out\%NAME%.mid / .wav / .mp3
echo 中间产物：图片同目录的 %NAME%.musicxml（可拖进 MuseScore 手改）
echo           %NAME%.marks.json（识别到的力度/速度）、%NAME%.homr.log（识谱日志）
pause
exit /b 0

:usage
echo 用法：把谱面图片（png / jpg / bmp / tif / webp）拖到这个 cmd 上
echo 速度：自动读谱面上的速度标记；读不到就用 75 BPM。
echo 想强制指定：识别.cmd 谱面.png 92   （第二个参数=速度 BPM）
echo 只要 MusicXML 不要音频：识别.cmd 谱面.png 75 --xml-only
pause
exit /b 1
