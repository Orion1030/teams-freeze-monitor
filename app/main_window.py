from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QRect, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.core.monitor import FreezeMonitor, MonitorConfig, MonitorStatus, MonitorSnapshot
from app.models.app_config import ConfigStore
from app.overlays.status_overlay import StatusOverlay
from app.settings_dialog import SettingsDialog
from app.ui.window_selector import WindowSelectorWidget
from app.utils.windows import process_dpi_awareness

LOG = logging.getLogger(__name__)


class LogEmitter(QObject):
    message = Signal(str)


class QTextEditLogHandler(logging.Handler):
    def __init__(self, emitter: LogEmitter) -> None:
        super().__init__(logging.INFO)
        self.emitter = emitter
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.emitter.message.emit(self.format(record))


STATUS_COLORS = {
    MonitorStatus.ACTIVE: "#22c55e",
    MonitorStatus.FROZEN: "#ef4444",
    MonitorStatus.UNCERTAIN: "#f59e0b",
    MonitorStatus.RECOVERING: "#f59e0b",
}


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Teams Freeze Monitor v{__version__}")
        self.resize(900, 720)

        self.config_store = ConfigStore()
        self.config = self.config_store.load()

        self.monitor = FreezeMonitor(self._create_monitor_config(), self)
        self.status_overlay = StatusOverlay()
        self._test_overlay_widget = None

        self._build_ui()
        self._connect_monitor()
        self._install_log_handler()
        # Show the status indicator immediately (play icon) so monitoring
        # can be started from the overlay itself.
        self._configure_status_overlay()
        self.append_log("Application started")
        self.append_log(f"Process DPI awareness: {process_dpi_awareness()}")
        LOG.info("Process DPI awareness: %s", process_dpi_awareness())

    def _create_monitor_config(self) -> MonitorConfig:
        return MonitorConfig(
            target_hwnd=self.config.target_hwnd,
            monitor_index=self.config.monitor_index,
            capture_fps=self.config.capture_fps,
            analysis_interval_ms=self.config.analysis_interval_ms,
            freeze_threshold=self.config.freeze_threshold,
            recovery_threshold=self.config.recovery_threshold,
            buffer_limit=self.config.buffer_limit,
            click_through=self.config.click_through,
        )

    def _build_ui(self) -> None:
        start_action = QAction("Start", self)
        start_action.triggered.connect(self.start_monitoring)
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        self.menuBar().addAction(start_action)
        self.menuBar().addAction(settings_action)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        controls = QHBoxLayout()
        self.start_button = QPushButton("Start Monitoring")
        self.stop_button = QPushButton("Stop Monitoring")
        self.pause_button = QPushButton("Pause")
        self.settings_button = QPushButton("Settings")
        self.window_selector = WindowSelectorWidget()
        self.window_selector.window_selected.connect(self._on_window_selected)
        if self.config.target_hwnd:
            self.window_selector._selected_hwnd = self.config.target_hwnd
            self.window_selector._update_display()

        self.stop_button.setEnabled(False)
        self.pause_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_monitoring)
        self.stop_button.clicked.connect(self.stop_monitoring)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.settings_button.clicked.connect(self.open_settings)
        self.test_overlay_button = QPushButton("Test Overlay")
        self.test_overlay_button.setToolTip(
            "Show a synthetic pattern over the target window/monitor for 8 seconds "
            "(click it to dismiss) — verifies overlay placement without Teams"
        )
        self.test_overlay_button.clicked.connect(self._test_overlay)
        for button in (self.start_button, self.stop_button, self.pause_button, self.settings_button):
            controls.addWidget(button)
        controls.addWidget(self.test_overlay_button)
        controls.addWidget(QLabel("Target:"))
        controls.addWidget(self.window_selector)
        controls.addStretch(1)
        layout.addLayout(controls)

        state_box = QGroupBox("State")
        state_grid = QGridLayout(state_box)
        self.status_label = QLabel("STOPPED")
        self.status_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.overlay_label = QLabel("HIDDEN")
        self.score_label = QLabel("-")
        self.buffer_label = QLabel("0")
        self.last_valid_label = QLabel("No")
        for row, (name, widget) in enumerate([
            ("Status", self.status_label),
            ("Frozen Overlay", self.overlay_label),
            ("MAD Score", self.score_label),
            ("Buffered Frames", self.buffer_label),
            ("Last Valid Frame", self.last_valid_label),
        ]):
            state_grid.addWidget(QLabel(name), row, 0)
            state_grid.addWidget(widget, row, 1)
        layout.addWidget(state_box)

        thresh_box = QGroupBox("Thresholds (MAD hysteresis)")
        thresh_grid = QGridLayout(thresh_box)
        thresh_grid.addWidget(QLabel("Freeze Threshold (below = stagnant)"), 0, 0)
        self.freeze_threshold_label = QLabel(f"{self.config.freeze_threshold:.2f}")
        thresh_grid.addWidget(self.freeze_threshold_label, 0, 1)
        thresh_grid.addWidget(QLabel("Recovery Threshold (above = motion)"), 1, 0)
        self.recovery_threshold_label = QLabel(f"{self.config.recovery_threshold:.2f}")
        thresh_grid.addWidget(self.recovery_threshold_label, 1, 1)
        layout.addWidget(thresh_box)

        log_box = QGroupBox("Log")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        log_layout.addWidget(self.log_view)
        layout.addWidget(log_box, stretch=1)

    def _connect_monitor(self) -> None:
        self.monitor.state_changed.connect(self._on_state_changed)
        self.monitor.log_message.connect(self.append_log)
        self.monitor.overlay_visibility_changed.connect(self._on_overlay_visibility)
        self.status_overlay.stop_requested.connect(self.stop_monitoring)
        self.status_overlay.start_requested.connect(self.start_monitoring)

    def _install_log_handler(self) -> None:
        self.log_emitter = LogEmitter()
        self.log_emitter.message.connect(self.append_log)
        self.log_handler = QTextEditLogHandler(self.log_emitter)
        logging.getLogger().addHandler(self.log_handler)

    def start_monitoring(self) -> None:
        try:
            if not self.monitor.start():
                QMessageBox.critical(self, "Start failed", "Failed to start capture")
                return
            self.start_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.pause_button.setEnabled(True)
            self.pause_button.setText("Pause")
            self.status_overlay.set_monitoring(True)
            self._configure_status_overlay()
            self.append_log("Monitoring started")
        except Exception as exc:
            LOG.exception("Failed to start monitoring")
            QMessageBox.critical(self, "Start failed", str(exc))

    def stop_monitoring(self) -> None:
        self.monitor.stop()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.pause_button.setEnabled(False)
        self.pause_button.setText("Pause")
        self.status_overlay.set_monitoring(False)
        self.status_label.setText("STOPPED")
        self.append_log("Monitoring stopped")

    def toggle_pause(self) -> None:
        paused = self.pause_button.text() == "Pause"
        self.monitor.pause(paused)
        self.pause_button.setText("Resume" if paused else "Pause")
        self.append_log("Monitoring paused" if paused else "Monitoring resumed")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            self.config = dialog.selected_config()
            self.config_store.save(self.config)
            self.monitor.configure(self._create_monitor_config())
            self._configure_status_overlay()
            self.freeze_threshold_label.setText(f"{self.config.freeze_threshold:.2f}")
            self.recovery_threshold_label.setText(f"{self.config.recovery_threshold:.2f}")
            self.append_log("Settings saved")

    def _on_window_selected(self, hwnd: int) -> None:
        self.config.target_hwnd = hwnd
        self.monitor.configure(self._create_monitor_config())
        self._configure_status_overlay()
        self.append_log("Target window updated")

    def _on_state_changed(self, snapshot: MonitorSnapshot) -> None:
        self.status_label.setText(snapshot.status.value)
        color = STATUS_COLORS.get(snapshot.status, "#6b7280")
        self.status_label.setStyleSheet(f"font-weight: bold; font-size: 14px; color: {color};")
        self.status_overlay.set_status(snapshot.status)
        self.score_label.setText(f"{snapshot.score:.2f}" if snapshot.score is not None else "-")
        self.buffer_label.setText(str(snapshot.buffered_frames))
        self.last_valid_label.setText("Yes" if snapshot.has_last_valid else "No")
        self._on_overlay_visibility(snapshot.overlay_visible)

    def _target_monitor(self):
        """Monitor (physical coords) hosting the target window, else the
        configured fallback monitor."""
        from app.utils.monitor_utils import enumerate_monitors, monitor_by_index

        if self.config.target_hwnd:
            try:
                import ctypes
                from ctypes import wintypes

                rect = wintypes.RECT()
                if ctypes.windll.user32.GetWindowRect(self.config.target_hwnd, ctypes.byref(rect)):
                    cx = (rect.left + rect.right) // 2
                    cy = (rect.top + rect.bottom) // 2
                    monitors = [m for m in enumerate_monitors() if not m.is_virtual]
                    for monitor in monitors:
                        if (monitor.left <= cx < monitor.left + monitor.width
                                and monitor.top <= cy < monitor.top + monitor.height):
                            return monitor
                    if monitors:
                        return min(
                            monitors,
                            key=lambda m: abs(m.left - cx) + abs(m.top - cy),
                        )
            except Exception:
                LOG.debug("Target monitor lookup failed; using fallback monitor", exc_info=True)
        return monitor_by_index(self.config.monitor_index)

    def _configure_status_overlay(self) -> None:
        try:
            monitor = self._target_monitor()
        except Exception as exc:
            self.append_log(f"Unable to position status indicator: {exc}")
            return
        self.status_overlay.configure(
            monitor,
            self.config.status_indicator_size,
            self.config.status_indicator_margin,
            self.config.click_through,
            True,
        )

    def _target_physical_rect(self) -> QRect:
        """Physical-pixel rect the frozen overlay would cover right now:
        the live target-window rect, else the fallback monitor rect."""
        if self.config.target_hwnd:
            try:
                import ctypes
                from ctypes import wintypes

                rect = wintypes.RECT()
                if ctypes.windll.user32.GetWindowRect(self.config.target_hwnd, ctypes.byref(rect)):
                    return QRect(int(rect.left), int(rect.top),
                                 int(rect.right - rect.left), int(rect.bottom - rect.top))
            except Exception:
                LOG.debug("GetWindowRect for test overlay failed", exc_info=True)
        monitor = self._target_monitor()
        return QRect(int(monitor.left), int(monitor.top), int(monitor.width), int(monitor.height))

    def _test_overlay(self) -> None:
        """Overlay self-check: synthetic pattern + status indicator, no Teams
        or freeze detection involved. Isolates placement/DPI/affinity bugs."""
        from app.overlays.frozen_overlay import FrozenOverlay

        rect = self._target_physical_rect()
        if self._test_overlay_widget is None:
            self._test_overlay_widget = FrozenOverlay()
        self._test_overlay_widget.show_test_pattern(rect)
        QTimer.singleShot(8000, self._hide_test_overlay)
        self._configure_status_overlay()
        self._log_display_diagnostics(rect)
        self.append_log(
            "Overlay TEST shown for 8s over the target rect (click it to dismiss). "
            "If you cannot see it, read the Display diagnostics lines in this log."
        )

    def _hide_test_overlay(self) -> None:
        if self._test_overlay_widget is not None and self._test_overlay_widget.is_visible():
            self._test_overlay_widget.hide_overlay()
            self.append_log("Overlay TEST hidden (timeout)")

    def _log_display_diagnostics(self, rect: QRect) -> None:
        from PySide6.QtGui import QGuiApplication

        from app.overlays.frozen_overlay import _screen_name
        from app.utils.monitor_utils import enumerate_monitors
        from app.utils.windows import process_dpi_awareness

        self.append_log(f"Display diagnostics: process DPI awareness = {process_dpi_awareness()}")
        self.append_log(f"Display diagnostics: test rect (physical) = {rect.getCoords()}")
        try:
            for screen in QGuiApplication.screens():
                g = screen.geometry()
                self.append_log(
                    f"Display diagnostics: Qt screen {_screen_name(screen)!r} "
                    f"logical geometry={g.getCoords()} DPR={screen.devicePixelRatio()}"
                )
        except Exception as exc:
            self.append_log(f"Display diagnostics: Qt screens unavailable: {exc}")
        try:
            for monitor in enumerate_monitors():
                self.append_log(
                    f"Display diagnostics: physical monitor[{monitor.index}] "
                    f"left={monitor.left} top={monitor.top} {monitor.width}x{monitor.height}"
                    f"{' (virtual)' if monitor.is_virtual else ''}"
                )
        except Exception as exc:
            self.append_log(f"Display diagnostics: physical monitors unavailable: {exc}")
        self.append_log(
            f"Display diagnostics: status indicator visible={self.status_overlay.isVisible()} "
            f"geometry={self.status_overlay.geometry().getCoords()}"
        )

    def _on_overlay_visibility(self, visible: bool) -> None:
        self.overlay_label.setText("VISIBLE" if visible else "HIDDEN")
        self.overlay_label.setStyleSheet("color: #ef4444; font-weight: bold;" if visible else "color: #22c55e;")

    def append_log(self, message: str) -> None:
        self.log_view.append(message)

    def closeEvent(self, event) -> None:
        self.monitor.stop()
        self.status_overlay.close()
        if self._test_overlay_widget is not None:
            self._test_overlay_widget.hide_overlay()
            self._test_overlay_widget.close()
        logging.getLogger().removeHandler(self.log_handler)
        super().closeEvent(event)
