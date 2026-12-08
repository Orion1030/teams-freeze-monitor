@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE="
for /f "delims=" %%P in ('where python 2^>nul') do (
  echo %%P | findstr /I "\\Microsoft\\WindowsApps\\" >nul
  if errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=%%P"
)

if not defined PYTHON_EXE set "PYTHON_EXE=python"

"%PYTHON_EXE%" -m pip install --upgrade pip
"%PYTHON_EXE%" -m pip install -r requirements.txt

"%PYTHON_EXE%" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --windowed ^
  --name TeamsFreezeMonitor ^
  --collect-all rapidocr ^
  --collect-all onnxruntime ^
  --add-data "config\settings.json;config" ^
  main.py

echo.
echo Build complete. Executable: dist\TeamsFreezeMonitor\TeamsFreezeMonitor.exe
endlocal

