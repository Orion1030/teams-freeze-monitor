@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE="
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not defined PYTHON_EXE set "PYTHON_EXE=python"

"%PYTHON_EXE%" -m pip install -r requirements.txt

"%PYTHON_EXE%" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --windowed ^
  --onefile ^
  --name TeamsFreezeMonitor ^
  --version-file version_info.txt ^
  --add-data "config\settings.json;config" ^
  --hidden-import winsdk.windows.graphics.directx.direct3d11 ^
  --hidden-import winsdk.windows.graphics.directx ^
  --hidden-import winsdk.windows.foundation ^
  --hidden-import winsdk.windows.system ^
  --hidden-import winsdk.windows.graphics ^
  --hidden-import winsdk.windows.ui ^
  --hidden-import winrt.windows.graphics.capture ^
  --hidden-import winrt.windows.graphics.capture.interop ^
  --hidden-import winrt.windows.ui ^
  main.py

echo.
echo Build complete. Executable: dist\TeamsFreezeMonitor.exe (v1.0.0)
endlocal
