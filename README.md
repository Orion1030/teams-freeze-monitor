# Teams Freeze Monitor

Teams Freeze Monitor is a lightweight Windows desktop app that watches a selected display, runs local OCR against periodic screenshots, and preserves the last clean screen image when Microsoft Teams shows connection-loss text. The frozen image is displayed as a frameless always-on-top overlay while monitoring continues in the background. After the configured number of healthy OCR checks, the overlay is removed.

The app does not use Teams APIs, authentication, browser extensions, administrative privileges, cloud OCR, OpenCV, image-difference checks, or external services.

## Features

- Multi-monitor selection using `mss`.
- Configurable capture and OCR intervals.
- Local RapidOCR + ONNX Runtime OCR.
- Configurable plain-text and regular-expression detection patterns.
- State machine with `CONNECTED`, `DISCONNECTED`, `RECOVERING`, `PAUSED`, and `ERROR`.
- In-memory last-valid screenshot preservation.
- Full-screen freeze overlay with Windows capture-exclusion when available.
- Temporary-hide capture fallback when capture exclusion is unavailable.
- Click-through overlay support.
- Bottom-right status indicator.
- Performance diagnostics for OCR duration, capture duration, memory, intervals, and skipped OCR requests.
- JSON configuration persistence in `%APPDATA%\TeamsFreezeMonitor\settings.json`.

## Install

Python 3.11 or newer is recommended.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If the Windows Store Python alias is first on PATH, `where.exe python` may show a broken `Microsoft\WindowsApps\python.exe` before the real interpreter. Use the real interpreter path shown by `where.exe python`, or disable the Store alias in Windows App Execution Aliases.

## Run

```powershell
python main.py
```

Open Settings, choose the monitor that contains Teams, adjust the capture/OCR intervals if needed, then click Start Monitoring.

## Test

The unit tests use mocked OCR/state inputs and do not require an active Teams meeting.

```powershell
python -m unittest discover -s tests
```

## Build Windows Executable

```powershell
.\build.bat
```

The executable is written to:

```text
dist\TeamsFreezeMonitor\TeamsFreezeMonitor.exe
```

## Architecture

The code is split into small modules:

- `app/core/screen_capture.py` captures selected monitors.
- `app/core/ocr_engine.py` owns the single RapidOCR engine instance.
- `app/core/pattern_matcher.py` normalizes OCR text and matches configured patterns.
- `app/core/state_manager.py` implements the connection state machine.
- `app/core/screenshot_manager.py` preserves the previous and current valid screenshots.
- `app/core/connection_monitor.py` coordinates timers, capture, OCR, state transitions, and Qt signals.
- `app/overlays/freeze_overlay.py` displays the frozen screenshot.
- `app/overlays/status_overlay.py` displays the small state indicator.
- `app/settings_dialog.py` edits monitor, performance, OCR, and pattern settings.

## State Machine

While connected, clean screenshots update the in-memory last-valid image. When OCR detects a disconnection pattern, the monitor enters `DISCONNECTED` immediately and freezes the previous clean screenshot. OCR continues while the overlay is visible.

If later OCR results do not contain a disconnection pattern, the monitor enters `RECOVERING`. The overlay remains visible until the configured healthy confirmation count is reached. If a disconnection pattern appears again during recovery, the healthy counter resets and the state returns to `DISCONNECTED`.

OCR failures, skipped OCR jobs, and timeouts are not treated as recovery.

## Manual Teams Test Guide

1. Join a Teams meeting or test call on the selected monitor.
2. Start Teams Freeze Monitor and confirm the status indicator is green.
3. Trigger a temporary network issue, for example by disconnecting Wi-Fi briefly.
4. Confirm the overlay appears when Teams displays reconnection text.
5. Confirm the frozen image is the last clean screen, not the reconnection message.
6. Restore the network and wait for two healthy OCR checks by default.
7. Confirm the overlay disappears and the status returns to green.
8. If Teams uses different wording, add those phrases in Settings > Detection.

## Low-Resource Tuning

Use the Ultra Lightweight profile on older laptops. It increases capture and OCR intervals and requires an extra healthy confirmation check. You can also enable an OCR region to scan only the part of the display where Teams usually shows connection messages.

## Windows Capture Exclusion

On supported Windows versions, the freeze and status overlays use `SetWindowDisplayAffinity` with `WDA_EXCLUDEFROMCAPTURE`. If Windows does not support capture exclusion for the overlay, the app temporarily hides the freeze overlay during its own capture operation, then restores it. This keeps OCR looking at the underlying display instead of the frozen image.

## Configuration

The bundled defaults live in `config/settings.json`. Runtime settings are saved to:

```text
%APPDATA%\TeamsFreezeMonitor\settings.json
```

For test automation, set `TFM_CONFIG_DIR` to redirect runtime configuration.

