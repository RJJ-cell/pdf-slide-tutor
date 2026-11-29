@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
py -3.14 -c "import pymupdf" >nul 2>&1
if not errorlevel 1 goto direct
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import pymupdf" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
".venv\Scripts\python.exe" server.py
if errorlevel 1 goto failed
exit /b 0
:direct
py -3.14 server.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Launch failed. Python 3 and PyMuPDF are required.
pause
exit /b 1
