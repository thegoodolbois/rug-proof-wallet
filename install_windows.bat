@echo off
setlocal
cd /d "%~dp0"
echo === Rug Proof Wallet - install (Windows) ===

where python >nul 2>nul
if errorlevel 1 (
  echo Python not found - installing Python 3.12 with winget...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo Close this window and run install_windows.bat again so Python is on the PATH.
  pause
  exit /b 1
)

echo Creating the app's own Python environment (.venv)...
python -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail

where ollama >nul 2>nul
if errorlevel 1 (
  echo Ollama not found - installing it with winget...
  winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
  set "PATH=%PATH%;%LOCALAPPDATA%\Programs\Ollama"
)

echo Downloading the two review models (about 2 GB, once)...
ollama pull gemma3:1b || goto :fail
ollama pull qwen2.5-coder:1.5b || goto :fail

echo.
echo Done. Start the app with run_windows.bat
pause
exit /b 0

:fail
echo.
echo Something failed above. Fix it and run install_windows.bat again.
pause
exit /b 1
