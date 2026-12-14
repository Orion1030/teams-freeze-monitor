# Teams Freeze Monitor

Teams Freeze Monitor watches a selected Microsoft Teams window with **visual stagnation detection (MAD)**. When the Teams video area stops changing for two consecutive analysis ticks, the app covers the Teams window with the last lag-verified live frame, so participants keep seeing the last moving image instead of a frozen one. When motion resumes for two consecutive ticks, the overlay is removed.

The app does not use Teams APIs, authentication, browser extensions, administrative privileges, OCR, OpenCV, cloud services, or network access. All processing is local NumPy + Qt.

> **Detection caveat:** MAD detects *visual stagnation*, not a confirmed Teams media disconnect. A genuinely static screen (no video, static slides, screen-share of a still image) can false-positive as frozen. The neutral hysteresis zone and lagged-frame promotion exist to reduce wrong-frame and flapping errors, but they cannot distinguish "frozen by Teams" from "intentionally still."

## Features

- Teams **window** selection (HWND) with a monitor fallback when no window is selected.
- Capture at a configurable FPS (default 30) on a dedicated capture thread.
- Independent analysis timer (default every 250 ms) processing only the newest frame from a size-1 latest-frame mailbox — capture never waits for analysis.
- Block MAD (mean absolute difference) over a 96×56 downsampled grayscale frame, pure NumPy.
- Dual-threshold hysteresis: `freeze_threshold` (default 1.0) and `recovery_threshold` (default 5.0), with a neutral hold zone between them.
- Lagged `LastValidFrame` promotion: the frozen image is the last *steady-ACTIVE* frame before the stagnant run, never a frame already classified frozen.
- Window-aligned frozen overlay: frameless, always-on-top, click-through (configurable), capture-excluded via `WDA_EXCLUDEFROMCAPTURE`, repositioned live if the Teams window moves/resizes or changes screen.
- Top-left status indicator on the target window's monitor with a start/stop (play/stop) toggle button that works even while the frozen overlay is visible.
- JSON configuration persistence in `%APPDATA%\TeamsFreezeMonitor\settings.json`.

## Architecture (v5.1)

One capture thread → one latest-frame mailbox → one analysis timer → one MAD analyzer → one decision owner (`FreezeMonitor`) → one overlay.

| Component | File | Responsibility |
|---|---|---|
| `CaptureManager` | `app/core/wgc_capture.py` | Capture only. Publishes newly owned NumPy frames (with timestamp + sequence) into the mailbox; never analyzes. WGC is attempted first and falls back to `mss` window-rectangle capture (see limitation below). `get_stats()` always returns the live outer window rect in physical pixels when an HWND is targeted. |
| `LatestFrameMailbox` | `app/core/wgc_capture.py` | Size-1 overwrite slot decoupling capture from analysis. Producer transfers ownership on `put()` and never mutates a published frame. |
| `FreezeMonitor` | `app/core/monitor.py` | Sole owner of orchestration: paused/duplicate checks, MAD validation, ring buffer, eligibility + lag promotion, classification, transitions, overlay show/hide + geometry sync, snapshots. |
| `MADAnalyzer` | `app/core/mad_analyzer.py` | Measurement only: grayscale → 96×56 area-average downsample → ROI validity (aspect, dynamic range, blank/edge checks) → block MAD vs previous *valid* frame. No thresholds, no Qt, no calibration. Invalid frames never advance the baseline. |
| `FrozenOverlay` | `app/overlays/frozen_overlay.py` | Display only: translucent always-on-top widget exactly covering the Teams window rect (converted physical → logical per monitor, DPI-aware); draws the stored frame 1:1. |
| `StatusOverlay` | `app/overlays/status_overlay.py` | Small top-left indicator + play/stop toggle on the target window's monitor. |
| `MainWindow` / `SettingsDialog` | `app/main_window.py`, `app/settings_dialog.py` | Wiring and presentation only. |

### Per-frame flow

1. Capture thread grabs the Teams window frame, copies it into an owned NumPy array, publishes it to the mailbox.
2. Analysis tick: paused or already-processed sequence → return immediately.
3. `MADAnalyzer` runs on the NumPy frame (read-only).
4. Invalid ROI → discard: no copy, no buffer append, no state change.
5. Valid with `score=None` (first valid / post-resume baseline) → append, no transition, no promotion.
6. Valid score → deep-copy into an owned `QImage`, compute next status with a pure `_next_status()` helper, append `BufferedFrame` with `eligible = (before == ACTIVE and after == ACTIVE)`.
7. Lag promotion: on a HIGH frame resulting in `ACTIVE`, promote `buffer[-2].frame` to `LastValidFrame` iff it was eligible.
8. `_sync_overlay()`: show on entering `FROZEN` (if a valid frame exists), hide on `RECOVERING → ACTIVE`, reposition if the window rect changed.
9. Emit `state_changed(snapshot)`.

### State machine (dual-threshold hysteresis)

Zones: `score < freeze_threshold` → **LOW**; `score >= recovery_threshold` → **HIGH**; between → **NEUTRAL** (hold current status).

| Current | LOW | HIGH | NEUTRAL |
|---|---|---|---|
| `ACTIVE` | → `UNCERTAIN` | stay `ACTIVE` | hold |
| `UNCERTAIN` | → `FROZEN` | → `ACTIVE` | hold |
| `FROZEN` | stay `FROZEN` | → `RECOVERING` | hold (overlay stays) |
| `RECOVERING` | → `FROZEN` (overlay stays) | → `ACTIVE` (overlay hides) | hold |

`recovery_threshold` is clamped to be `>= freeze_threshold`.

### Expected latency

At defaults (250 ms analysis interval, two qualifying observations each way): **approximately 500–750 ms** to freeze and to recover, plus capture-frame age and scheduling jitter. Lower `analysis_interval_ms` (minimum 50 ms) to shorten this, at higher CPU cost.

### Capture exclusion limitation (mss path)

Windows Graphics Capture of the Teams window would intrinsically exclude the overlay. The Python `winsdk` binding does not expose the `CreateFromD3D11Device` factory needed for surface readback, so capture falls back to `mss` screen-rectangle capture of the window rect. In that path the overlay must be excluded via `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` — implemented in `app/utils/windows.py`, with a warning if only the legacy `WDA_MONITOR` fallback is available. The frozen overlay is a plain **opaque** window (not a per-pixel-alpha layered window), because affinity-excluded layered windows fail to composite on some laptop GPU/driver stacks even though Win32 still reports them visible. The app's **Test Overlay** button uses the identical production window setup — if the test pattern is visible on a machine, the real frozen overlay will be too. The small status indicator intentionally skips capture exclusion (its few pixels do not materially affect MAD). Click-through is likewise implemented via `WM_NCHITTEST → HTTRANSPARENT` instead of `WS_EX_LAYERED|WS_EX_TRANSPARENT` window styles, which trigger the same invisibility on affected stacks.

**Mandatory manual validation:** with the overlay visible, let Teams recover underneath and confirm the overlay hides (i.e. recovery is still detectable and the freeze is not self-sustaining). If your Windows build does not honor capture exclusion for DXGI duplication, the overlay would mask recovery; in that case do not rely on the mss path.

## Configuration

Bundled defaults live in `config/settings.json`; runtime settings are saved to `%APPDATA%\TeamsFreezeMonitor\settings.json` (override with `TFM_CONFIG_DIR`).

| Setting | Default | Range |
|---|---|---|
| `target_hwnd` | `null` (monitor fallback) | HWND |
| `monitor_index` | `1` | mss monitor index |
| `capture_fps` | `30` | 1–30 |
| `analysis_interval_ms` | `250` | 50–1000 |
| `freeze_threshold` | `1.0` | 0–255 |
| `recovery_threshold` | `5.0` | 0–255 (clamped ≥ freeze) |
| `buffer_limit` | `20` | 4–60 |
| `click_through` | `true` | bool |
| `status_indicator_size` / `_margin` | `18` / `18` | px |

Legacy keys from older configs (e.g. `mad_threshold`, OCR/pattern settings) are ignored safely.

## Install

Python 3.11+ on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If the Windows Store Python alias shadows the real interpreter, use the real path from `where.exe python` or disable the Store alias in Windows App Execution Aliases.

## Run

```powershell
python main.py
```

1. Click **Select Teams Window...** and pick the Teams meeting window (or leave unselected to use the fallback monitor).
2. Optionally open **Settings** to tune capture FPS, analysis interval, thresholds, buffer, and the status indicator.
3. Click **Start Monitoring** (or the play button on the top-left status indicator).
4. Colors: green = `ACTIVE`, amber = `UNCERTAIN`/`RECOVERING`, red = `FROZEN`, gray = stopped. The overlay button toggles stop (■) while running and play (▶) while stopped; stopping hides the frozen overlay without closing the app.

## Test

```powershell
python -m pytest tests -q
```

Unit tests use synthetic frames and mocked geometry; no Teams meeting is required. They cover the lagged-frame rule, dual-threshold transitions, neutral hold, invalid/duplicate/pause handling, buffer eviction, overlay geometry sync, and config load/save/clamp. `python test_monitor.py` runs a 15-second hardware check against a real Teams window.

### Manual Teams test guide

1. Join a Teams meeting/test call with moving video on the selected window; confirm status is green (`ACTIVE`) and MAD scores fluctuate.
2. Freeze the video (pause the incoming stream or disconnect the network briefly).
3. Within ~0.5–0.75 s the status should go amber (`UNCERTAIN`) then red (`FROZEN`), and the overlay should show the last moving frame — not the frozen/stagnant one.
4. Restore motion: status goes amber (`RECOVERING`), then green (`ACTIVE`), and the overlay disappears.
5. **Capture-exclusion check:** while the overlay is visible, confirm recovery is still detected (step 4). If the overlay never hides, capture exclusion is not honored on your build — see the limitation note above.
6. Move/resize the Teams window (including to another monitor) while frozen; the overlay should follow without restarting monitoring.
7. Click the ■ stop button on the status indicator while frozen: monitoring stops and the overlay disappears; click ▶ to restart.
8. False-positive check: show a genuinely static screen for 10 s. It will (by design) be classified `FROZEN`; raise/lower thresholds in Settings if your typical content needs different sensitivity.

## Build Windows Executable

```powershell
.\build.bat
```

Produces a one-file windowed executable at `dist\TeamsFreezeMonitor.exe` (v1.0.0, via `version_info.txt`). `build.bat` is the source of truth for packaging flags.

## Troubleshooting

- **Overlay never appears:** no eligible lagged frame exists yet (e.g. static screen from the moment monitoring started) — by design `FROZEN` shows nothing until a steady-`ACTIVE` frame has been promoted. Move the video for a few seconds after starting.
- **Overlay appears with no video / static slides:** expected MAD false positive; tune thresholds or analysis interval for your content.
- **Overlay on the wrong monitor:** the overlay follows the Teams window rect; re-select the target window and check DPI scaling on mixed-DPI desktops.
- **Warning "WDA_EXCLUDEFROMCAPTURE unavailable":** your Windows build only supports the legacy fallback; run the capture-exclusion manual test above before relying on recovery detection.
- **Overlay invisible on a scaled laptop display (125%/150%/175%):** the app forces `PER_MONITOR_AWARE_V2` at startup before creating any window (check the startup log line `Process DPI awareness: ...` — it should read `PER_MONITOR`). Click **Test Overlay** and read the Display diagnostics lines; they show Qt screens/DPR, physical monitors, and the test rect actually used.
- **High CPU:** lower `capture_fps` and increase `analysis_interval_ms` in Settings. Effective analysis rate never exceeds the capture rate.
