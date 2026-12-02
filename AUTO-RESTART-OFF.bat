@echo off
REM  NEXUS IB - stop starting the desk at Windows sign-in. Removes only
REM  the file AUTO-RESTART-ON.bat wrote; the desk itself is untouched.

setlocal
set "ENTRY=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\NEXUS IB.cmd"
if exist "%ENTRY%" (
  del "%ENTRY%"
  echo.
  echo   Auto restart is OFF. NEXUS IB will not start at sign-in.
) else (
  echo.
  echo   Auto restart was already off - nothing to remove.
)
echo.
pause
