@echo off
rem Double-click to remove the qbt-stats service. Your statistics are kept unless you choose to delete them.
cd /d "%~dp0"
if not exist install.py cd ..
title Remove qbt-stats
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
set /p A="Also delete all recorded statistics? This can't be undone. [y/N] "
if /i "%A%"=="y" (%PY% install.py --uninstall --purge) else (%PY% install.py --uninstall)
pause
