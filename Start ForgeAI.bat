@echo off
setlocal EnableExtensions
title ForgeAI
cd /d "%~dp0"

set "VENVPY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%VENVPY%" goto :install
"%VENVPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto :install
if not exist "%~dp0scripts\forgeai_setup.py" goto :install

echo.
echo  ============================================================
echo    ForgeAI
echo  ============================================================
echo.
"%VENVPY%" "%~dp0scripts\forgeai_setup.py" launch %*
if errorlevel 1 goto :failed
exit /b 0

:install
echo  ForgeAI is not installed yet, so the installer will run first.
echo.
call "%~dp0Install ForgeAI.bat" %*
exit /b %errorlevel%

:failed
echo.
echo  ForgeAI could not start. Read the message above.
echo  If it mentions a missing package or file, run Install ForgeAI.bat again.
echo.
pause
exit /b 1
