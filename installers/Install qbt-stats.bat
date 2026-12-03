@echo off
rem Double-click to install or update qbt-stats on Windows.
cd /d "%~dp0"
if not exist install.py cd ..
title qbt-stats installer
echo qbt-stats installer
echo ===================
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python 3.9 or newer is needed and was not found.
  echo Install it from https://www.python.org/downloads/ - it opens now.
  echo Tick "Add python.exe to PATH", then double-click this file again.
  start "" https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% install.py --guided %*
if errorlevel 1 (
  echo.
  echo Installation did not finish; see the message above.
)
pause
