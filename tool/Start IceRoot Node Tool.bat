@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" goto deps
echo First start: preparing the tool (about a minute)...
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo Python 3 was not found. Install it from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH"^), then start this file again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
:deps
fc /b requirements.txt ".venv\installed-requirements.txt" >nul 2>nul && goto run
echo Installing the packages the tool needs...
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 (
  echo Installing packages failed. Check the internet connection and try again.
  pause
  exit /b 1
)
copy /y requirements.txt ".venv\installed-requirements.txt" >nul
:run
start "" ".venv\Scripts\pythonw.exe" "%~dp0iceroot_node_tool.pyw" %*
