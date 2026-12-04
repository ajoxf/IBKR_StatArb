@echo off
REM  NEXUS IB - EDGE REPORT. Double-click to test every enabled pair:
REM  its Algo replayed over the last 30 days of IBKR candles, then the
REM  same trades entered at random, both halves of the window, how fast
REM  the spread reverts and whether the pair holds on a year of daily
REM  bars. IB Gateway / TWS must be logged in. Nothing is ever sent.
REM
REM  The report opens in the browser; it is also kept in reports\.
REM  Plain ASCII on purpose.

setlocal
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
title NEXUS IB - edge report
cd /d "%~dp0"

set "PY="
py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY py -3.14 -c "import sys" >nul 2>&1 && set "PY=py -3.14"
if not defined PY py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>&1 && set "PY=python"
if not defined PY (
    echo   No Python found - start the desk once with START-TRADING.bat.
    pause
    exit /b 1
)

%PY% tools\edge_report.py %*
if errorlevel 1 (
    echo.
    echo   The edge report stopped - the reason is above.
    pause
    exit /b 1
)
for /f "delims=" %%F in ('dir /b /o-d "reports\edge_report_*.html" 2^>nul') do (
    start "" "reports\%%F"
    goto opened
)
:opened
echo.
pause
