from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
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

from app.core.monitor import FreezeMonitor, MonitorConfig, MonitorStatus, MonitorSnapshot
from app.models.app_config import ConfigStore
from app.overlays.status_overlay import StatusOverlay
from app.settings_dialog import SettingsDialog
from app.ui.window_selector import WindowSelectorWidget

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
        self.setWindowTitle("Teams Freeze Monitor")
        self.resize(900, 720)

        self.config_store = ConfigStore()
        self.config = self.config_store.load()

        self.monitor = FreezeMonitor(self._create_monitor_config(), self)
        self.status_overlay = StatusOverlay()

        self._build_ui()
        self._connect_monitor()
        self._install_log_handler()
        self.append_log("Application started")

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
        for button in (self.start_button, self.stop_button, self.pause_button, self.settings_button):
            controls.addWidget(button)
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
            self.freeze_threshold_label.setText(f"{self.config.freeze_threshold:.2f}")
            self.recovery_threshold_label.setText(f"{self.config.recovery_threshold:.2f}")
            self.append_log("Settings saved")

    def _on_window_selected(self, hwnd: int) -> None:
        self.config.target_hwnd = hwnd
        self.monitor.configure(self._create_monitor_config())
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

    def _configure_status_overlay(self) -> None:
        try:
            from app.utils.monitor_utils import monitor_by_index
            monitor = monitor_by_index(self.config.monitor_index)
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
        self.status_overlay.set_monitoring(True)

    def _on_overlay_visibility(self, visible: bool) -> None:
        self.overlay_label.setText("VISIBLE" if visible else "HIDDEN")
        self.overlay_label.setStyleSheet("color: #ef4444; font-weight: bold;" if visible else "color: #22c55e;")

    def append_log(self, message: str) -> None:
        self.log_view.append(message)

    def closeEvent(self, event) -> None:
        self.monitor.stop()
        self.status_overlay.close()
        logging.getLogger().removeHandler(self.log_handler)
        super().closeEvent(event)
