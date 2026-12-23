@echo off
rem Builds a standalone RugProofWallet.exe (no Python needed to run it). Run install_windows.bat first.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run install_windows.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install pyinstaller || goto :fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --windowed --name RugProofWallet ^
  --collect-submodules rugproof launcher.py || goto :fail
echo.
echo Done: dist\RugProofWallet.exe  (it keeps its data in a "data" folder next to the exe)
pause
exit /b 0
:fail
echo Build failed - see the messages above.
pause
exit /b 1
