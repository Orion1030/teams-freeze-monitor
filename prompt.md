# Project: Teams Freeze Monitor

## Complete Software Development Specification

Act as a Senior Python Desktop Application Engineer and Windows GUI Architect.

Your task is to design and implement a lightweight Windows desktop application called **Teams Freeze Monitor**.

The application's primary purpose is to preserve the last visible screen image when Microsoft Teams experiences a network disconnection or reconnection event.

The application must monitor a selected display, periodically capture screenshots, perform OCR to identify connection-related messages, and display the last valid screenshot as a full-screen overlay until the Teams connection recovers.

This application must be practical, lightweight, reliable, and easy to operate during meetings.

---

# 1. Core Requirements

Build a native Windows desktop application using Python.

The application must:

- Support multiple monitors.
- Allow users to select which monitor to monitor.
- Capture screenshots(full screen) at a _configurable interval_.
- Perform local OCR on captured screenshots at a _configurable Interval_.
- Detect disconnection and reconnection messages using _configurable text patterns_.
- Preserve the last valid full screenshot of the screen when a disconnection is detected.
- Display that screenshot as an always-on-top overlay without any outline or other additionals.
- Continue monitoring the underlying screen while the overlay is visible.
- Automatically remove the overlay when the connection recovers.
- Display a small connection-status indicator always in the bottom-right corner.

The application must work independently of Microsoft Teams' internal APIs.

Do not require Teams authentication, browser extensions, administrative privileges, or access to Teams internal processes.

# 2. Technology Stack

Use the following technologies:

| Component            | Technology                         |
| -------------------- | ---------------------------------- |
| Programming language | Python 3.11+                       |
| GUI framework        | PySide6                            |
| Screen capture       | mss                                |
| OCR engine           | RapidOCR                           |
| OCR runtime          | ONNX Runtime                       |
| Text matching        | Python re / standard library       |
| Configuration        | JSON                               |
| Image display        | QPixmap / QImage                   |
| Windows integration  | ctypes / Win32 APIs when necessary |

Required packages:

pip install PySide6 mss rapidocr onnxruntime

Do not use OpenCV.

Do not use:

- OpenCV
- Computer vision models
- Object detection models
- Background image-difference calculations
- Cloud OCR services
- External APIs
- Remote AI inference services

All OCR processing must run locally.

# 3. Application Architecture

Implement a modular architecture.

Suggested project structure:

teams_freeze_monitor/
│
├── main.py
├── requirements.txt
├── README.md
│
├── app/
│ ├── **init**.py
│ ├── main_window.py
│ ├── settings_dialog.py
│ ├── status_indicator.py
│ │
│ ├── core/
│ │ ├── screen_capture.py
│ │ ├── ocr_engine.py
│ │ ├── pattern_matcher.py
│ │ ├── connection_monitor.py
│ │ ├── screenshot_manager.py
│ │ └── state_manager.py
│ │
│ ├── overlays/
│ │ ├── freeze_overlay.py
│ │ └── status_overlay.py
│ │
│ ├── models/
│ │ ├── app_config.py
│ │ └── connection_state.py
│ │
│ └── utils/
│ ├── logging_config.py
│ └── monitor_utils.py
│
├── config/
│ └── settings.json
│
└── logs/

Keep GUI, capture, OCR, detection, state management, and overlay logic independent.

Use Qt signals and slots for communication between worker threads and GUI components.

# 4. Multi-Monitor Screen Capture

Use mss to capture screenshots.

Requirements:

- Enumerate all available monitors.
- Display monitor names, dimensions, and resolutions in the settings interface.
- Allow selection of the desired monitor.
- Support primary and secondary monitors.
- Support monitors with different resolutions.
- Handle monitor disconnection or resolution changes gracefully.
- Allow the user to change the selected monitor without restarting the application.

Default capture interval: 2 seconds.

Allow configurable intervals between 1 and 10 seconds.

Screen capture must continue even while the freeze overlay is visible.

IMPORTANT:

Never capture the application's own overlay as the source screenshot.

Use the underlying display capture mechanism and appropriate Windows capture-exclusion support where available.

If capture exclusion is unavailable, implement a reliable fallback.

# 5. OCR Engine

Use RapidOCR with ONNX Runtime.

All processing must be local.

Requirements:

- Initialize the OCR engine only once.
- Reuse the OCR engine instance.
- Do not reload the OCR model for every screenshot.
- Extract recognized text from screenshots.
- Normalize text before pattern matching.
- Handle OCR errors without crashing the application.
- Keep OCR processing off the GUI thread.
- Avoid overlapping OCR jobs.
- Skip or coalesce pending capture jobs if OCR is still processing.

The application must remain responsive even when OCR takes longer than expected.

Do not use unnecessary image-processing operations.

# 6. Configurable Connection Detection

Implement a configurable pattern-matching system.

Users must be able to add, edit, remove, enable, and disable patterns.

Support both:

- Plain text matching.
- Regular expression matching.

Default disconnection patterns:

- Reconnecting
- Reconnecting...
- Connection lost
- Trying to reconnect
- Network connection is poor
- Poor network quality
- You're experiencing network issues
- Unable to connect
- Connection interrupted
- Attempting to reconnect

Default recovery patterns:

- Connection restored
- Connected
- You're connected

These are initial examples, not guaranteed exact Teams messages. Users must be able to customize them.

Matching must be case-insensitive.

Normalize OCR text by:

- Converting to lowercase.
- Removing redundant whitespace.
- Handling line breaks.
- Handling common OCR punctuation differences.

The application must log which pattern triggered a state transition.

IMPORTANT:

Absence of a disconnection message does NOT automatically prove that Teams has recovered.

Implement a recovery confirmation strategy:

- When a disconnection pattern is detected, enter DISCONNECTED state immediately.
- Continue capturing and running OCR.
- When no disconnection pattern is detected, consider the result a potential recovery.
- Require two consecutive healthy OCR results before removing the overlay.
- If a disconnection pattern reappears during recovery confirmation, reset the healthy counter.

Make the healthy confirmation count configurable.

# 7. Connection State Machine

Implement a clear state machine.

States:

1. CONNECTED
2. DISCONNECTED
3. RECOVERING
4. PAUSED
5. ERROR

Expected transitions:

CONNECTED:

- Normal monitoring.
- Save the latest valid screenshot.
- Status indicator is green.

DISCONNECTED:

- A configured disconnection pattern is detected.
- Preserve the last valid screenshot.
- Display the freeze overlay.
- Status indicator becomes red.

RECOVERING:

- Disconnection text is no longer detected.
- Continue displaying the frozen screenshot.
- Continue monitoring.
- Wait for the required consecutive healthy checks.

CONNECTED:

- Recovery is confirmed.
- Remove the freeze overlay.
- Resume normal screenshot updates.
- Status indicator becomes green.

PAUSED:

- Stop monitoring.
- Hide or remove the overlay.
- Show a neutral status indicator.

ERROR:

- Display an appropriate error status.
- Log the error.
- Do not crash the application.

Avoid race conditions and inconsistent state transitions.

# 8. Last Valid Screenshot Management

This is one of the most important parts of the application.

Maintain a last_valid_screenshot variable or equivalent managed screenshot object.

Rules:

1. While CONNECTED, continuously update the last valid screenshot.
2. When a disconnection is detected, immediately stop replacing the last valid screenshot.
3. Display the preserved screenshot.
4. Continue capturing screenshots and performing OCR in the background.
5. Do not replace the frozen screenshot during DISCONNECTED or RECOVERING.
6. Once recovery is confirmed, remove the overlay.
7. Resume updating the last valid screenshot.

The screenshot must be copied into independent memory before the capture buffer is released.

Avoid unnecessary screenshot file writes.

Prefer in-memory image management.

Optionally allow users to save the last frozen screenshot manually for debugging.

# 9. Freeze Overlay

Implement a frameless, full-screen, always-on-top PySide6 window.

Requirements:

- Display the last valid screenshot at the original monitor resolution.
- Cover the entire selected monitor.
- Preserve the screenshot aspect ratio.
- Do not introduce unnecessary scaling artifacts.
- Hide the overlay immediately after recovery is confirmed.
- Keep the overlay visible while the application continues monitoring.
- Support multiple monitors.
- Handle display resolution changes.
- Avoid interfering with other displays.

Windows integration:

Investigate and implement SetWindowDisplayAffinity with WDA_EXCLUDEFROMCAPTURE where supported.

The overlay must not be captured by the application's own screenshot monitoring process.

Support a click-through mode using appropriate Windows extended window styles.

Make click-through configurable.

Provide an emergency hotkey to hide the overlay.

Suggested default: Ctrl + Shift + F12.

Do not let the overlay prevent the user from accessing the underlying desktop or controlling Teams.

# 10. Connection Status Indicator

Display a small circular indicator in the bottom-right corner of the selected monitor.

States:

CONNECTED:

- Green filled circle.

DISCONNECTED:

- Red filled circle.

RECOVERING:

- Yellow filled circle.

PAUSED:

- Gray filled circle.

ERROR:

- Orange filled circle.

The indicator must:

- Remain visible above the freeze overlay.
- Have a small, unobtrusive design.
- Be positioned with configurable margins.
- Support adjustable size.
- Optionally display a tooltip with the current state.
- Avoid intercepting mouse clicks when click-through mode is enabled.

The indicator should be independent of the freeze overlay so that it remains visible even when the frozen screenshot is displayed.

# 11. Main Application Interface

Build a clean, modern, compact desktop GUI.

The main window should contain:

### Monitoring Section

- Start Monitoring button.
- Stop Monitoring button.
- Pause/Resume button.
- Current connection state.
- Selected monitor.
- Last capture time.
- Last OCR execution time.

### Display Settings

- Monitor selection dropdown.
- Capture interval setting.
- Overlay enable/disable option.
- Click-through option.
- Status indicator enable/disable option.

### Detection Settings

Provide a dedicated configuration interface for:

- Disconnection patterns.
- Recovery patterns.
- Plain-text or regex matching.
- Case sensitivity.
- Healthy confirmation count.

Allow users to add and remove patterns dynamically.

### Status Section

Show:

- Current monitoring state.
- Last detected pattern.
- Last successful OCR time.
- Number of captures.
- Number of OCR executions.
- Total disconnection events.
- Last recovery time.

### Logging Section

Provide a lightweight log viewer.

Log important events such as:

- Application started.
- Monitoring started.
- Monitoring paused.
- Screenshot captured.
- OCR completed.
- Disconnection detected.
- Freeze overlay displayed.
- Recovery detected.
- Freeze overlay removed.
- Errors.

Avoid logging every routine capture at INFO level. Use DEBUG level for high-frequency events.

# 12. Configuration Persistence

Save application settings in JSON.

Example configuration:

{
"monitor_index": 1,
"capture_interval_seconds": 2,
"ocr_enabled": true,
"overlay_enabled": true,
"click_through": true,
"status_indicator_enabled": true,
"recovery_confirmation_count": 2,
"disconnection_patterns": [
"Reconnecting",
"Connection lost",
"Trying to reconnect",
"Network connection is poor"
],
"recovery_patterns": [
"Connection restored",
"Connected"
]
}

Load settings at startup.

Save changes automatically or when the user clicks Apply.

Handle missing or invalid configuration files gracefully.

Provide default settings if the configuration file cannot be loaded.

Store configuration and logs in an appropriate user-writable application data directory.

# 13. Performance Requirements

Performance is a major priority.

This application must be lightweight enough to run alongside Microsoft Teams without noticeably affecting meeting quality.

Requirements:

- No OpenCV.
- No background image comparison.
- No unnecessary image processing.
- No GPU requirement.
- No external API calls.
- No continuous high-frequency polling.
- No unnecessary disk writes.
- OCR must run in a worker thread.
- Only one OCR task should run at a time.
- Reuse the OCR engine.
- Release unused screenshot buffers.
- Avoid memory leaks.
- Avoid creating multiple overlay windows.
- Avoid excessive CPU usage.

Default capture interval: 2 seconds.

Allow the user to increase the interval to reduce CPU consumption.

Measure and log OCR execution time so that performance can be evaluated.

Do not claim performance targets without measuring them.

# 14. Reliability and Error Handling

Handle:

- OCR initialization failure.
- Screenshot capture failure.
- Monitor disconnection.
- Monitor resolution changes.
- Invalid regex patterns.
- Invalid configuration files.
- GUI exceptions.
- Worker thread exceptions.
- Overlay creation failure.
- Application shutdown during OCR processing.

The application must never crash merely because one screenshot or OCR execution fails.

If OCR temporarily fails, preserve the current state rather than incorrectly declaring the connection recovered.

If the application is paused or stopped, ensure all worker threads shut down safely.

# 15. Testing Requirements

Implement tests for:

- Pattern matching.
- Case-insensitive matching.
- Regex matching.
- OCR result normalization.
- State transitions.
- Recovery confirmation.
- Screenshot preservation.
- Repeated disconnection events.
- OCR failures.
- Configuration loading and saving.

Use mocked OCR output for unit tests.

Do not require an active Teams meeting to run unit tests.

Also provide a manual testing guide for testing with an actual Teams meeting.

# 16. Build and Distribution

The application should eventually be distributable as a standalone Windows executable.

Use PyInstaller.

Requirements:

- Provide a build script.
- Include required OCR model files.
- Ensure ONNX Runtime dependencies are packaged correctly.
- Avoid requiring Python to be installed on the target machine.
- Provide a README with installation, usage, configuration, and troubleshooting instructions.

Start with a working Python source implementation before optimizing executable packaging.

# 17. Development Workflow

Follow this implementation sequence:

Phase 1:

- Set up project structure.
- Implement monitor enumeration.
- Implement screen capture.
- Implement OCR initialization and execution.
- Implement pattern matching.

Phase 2:

- Implement connection state machine.
- Implement screenshot preservation.
- Implement recovery confirmation.

Phase 3:

- Implement freeze overlay.
- Implement bottom-right status indicator.
- Implement click-through behavior.
- Implement capture exclusion.

Phase 4:

- Implement main GUI.
- Implement configuration interface.
- Implement JSON persistence.
- Implement logging.

Phase 5:

- Implement tests.
- Fix concurrency and resource issues.
- Validate multi-monitor behavior.
- Validate actual Teams disconnection and recovery behavior.

Phase 6:

- Implement PyInstaller packaging.
- Write documentation.

Do not attempt to implement everything in one giant file.

Use clean, maintainable, modular Python code.

# 18. Important Engineering Constraints

1. The application must never attempt to control or modify Teams' network connection.
2. It must never terminate or restart Teams.
3. It must never interfere with Teams' audio or video processing.
4. It must monitor the visual state of the selected display only.
5. It must not depend on Teams internal APIs.
6. It must not use OpenCV or computer vision.
7. It must not upload screenshots or OCR results anywhere.
8. It must preserve the last valid screenshot in memory.
9. It must continue monitoring while the overlay is visible.
10. It must never treat an OCR exception or missing OCR result as proof of recovery.
11. It must not overwrite the frozen screenshot until recovery is confirmed.
12. It must keep the GUI responsive during capture and OCR.

# Additional Requirement: Low-Resource Hardware Optimization

The application must prioritize compatibility with older Windows laptops and low-performance CPUs.

Performance is more important than sophisticated detection.

Strict requirements:

1. Do not use OpenCV.
2. Do not use computer vision or image-difference algorithms.
3. Use ONNX Runtime CPU execution by default.
4. Do not require a dedicated GPU.
5. Initialize the OCR engine only once.
6. Use a single OCR worker thread.
7. Never allow multiple OCR operations to execute simultaneously.
8. Separate screenshot capture frequency from OCR frequency.
9. Support configurable capture and OCR intervals.
10. Provide Ultra Lightweight, Balanced, and Responsive performance profiles.
11. Allow optional OCR-region selection to reduce recognition workload.
12. Keep the full-screen screenshot available for the freeze overlay.
13. Avoid continuous disk writes.
14. Reuse buffers where practical.
15. Measure OCR execution duration and expose it in application diagnostics.

Default Balanced profile:

- Capture interval: 2 seconds.
- OCR interval: 3 seconds.
- OCR concurrency: 1.
- Recovery confirmation: 2 consecutive healthy checks.
  But it should be customizable.

If OCR takes longer than the configured interval, skip or coalesce pending OCR requests rather than building an execution queue.

Never interpret a skipped OCR operation, timeout, or OCR exception as proof that Teams has recovered.

Provide a performance diagnostics panel showing:

- Average OCR execution time.
- Maximum OCR execution time.
- Capture duration.
- Approximate application memory consumption.
- Current monitoring interval.
- Number of skipped OCR requests.

The application should remain usable on older dual-core Windows laptops with limited RAM. Do not claim compatibility or resource targets without testing on actual hardware.

# 19. Expected Deliverables

Provide:

1. Complete Python source code.
2. Modular project structure.
3. requirements.txt.
4. Default settings.json.
5. README.md.
6. Unit tests.
7. PyInstaller build script.
8. Instructions for running the application.
9. Instructions for testing with Microsoft Teams.
10. Explanation of the architecture and state machine.

Do not provide pseudo-code or incomplete placeholder implementations.

Implement actual working functionality.

If any Windows-specific behavior requires additional investigation, clearly explain the limitation and implement the best reliable fallback.

Start by creating the project structure and implementing Phase 1. Continue through the remaining phases, testing each phase before proceeding.

At the end, provide the exact commands needed to install dependencies, run the application, execute tests, and build the Windows executable with bat fil
