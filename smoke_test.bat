@echo off
cd /d "%~dp0backend"
call .venv\Scripts\activate.bat
echo === Sandbox check (no model needed) ===
python scripts\smoke_sandbox.py
if errorlevel 1 goto :done
echo.
echo === Chat, agent and tool-creation check (needs the API running and Ollama) ===
python scripts\smoke_chat.py %*
:done
pause
