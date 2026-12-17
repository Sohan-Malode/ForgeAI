@echo off
setlocal EnableExtensions
title Install ForgeAI
cd /d "%~dp0"

echo.
echo  ============================================================
echo    Install ForgeAI
echo  ============================================================
echo.

if not exist "%~dp0scripts\forgeai_setup.py" goto :missing

rem --- Find Python 3.10 or newer, and install it with winget if it is missing ---
call :find_python
if defined PY goto :have_python

echo  Python 3.10 or newer was not found. Trying to install it with winget...
where winget >nul 2>&1
if errorlevel 1 goto :no_winget
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
call :find_python
if defined PY goto :have_python

:no_winget
echo.
echo  Could not find or install Python automatically.
echo  Install Python 3.12 from https://www.python.org/downloads/windows/
echo  and tick "Add python.exe to PATH" in its installer. Then run this file again.
start "" "https://www.python.org/downloads/windows/"
goto :failed

:have_python
echo  Using Python: %PY%
"%PY%" "%~dp0scripts\forgeai_setup.py" install %*
if errorlevel 1 goto :failed
exit /b 0

:missing
echo  The ForgeAI files are not next to this file.
echo  If you opened the downloaded ZIP without extracting it, right-click the ZIP,
echo  choose "Extract All", and run Install ForgeAI.bat from the extracted folder.
goto :failed

:failed
echo.
echo  ForgeAI was not installed. Read the message above, fix it, and run this file again.
echo  If you need help, send a screenshot of this window.
echo.
pause
exit /b 1

rem ---------------------------------------------------------------------------
:find_python
set "PY="
for %%V in (3.13 3.12 3.11 3.10) do (
  if not defined PY (
    for /f "usebackq delims=" %%P in (`py -%%V -c "import sys; print(sys.executable)" 2^>nul`) do call :check_py "%%P"
  )
)
if not defined PY (
  for /f "usebackq delims=" %%P in (`python -c "import sys; print(sys.executable)" 2^>nul`) do call :check_py "%%P"
)
if not defined PY (
  for %%D in (313 312 311 310) do (
    if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%D\python.exe" call :check_py "%LOCALAPPDATA%\Programs\Python\Python%%D\python.exe"
    if not defined PY if exist "%ProgramFiles%\Python%%D\python.exe" call :check_py "%ProgramFiles%\Python%%D\python.exe"
  )
)
exit /b 0

:check_py
"%~1" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=%~1"
exit /b 0
