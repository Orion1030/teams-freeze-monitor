from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.calibration import CalibrationStatus
from app.core.monitor import FreezeMonitor, MonitorConfig
from app.core.state_machine import FreezeState, OverlayState
from app.models.app_config import AppConfig, ConfigStore
from app.overlays.frozen_overlay import FrozenOverlay
from app.overlays.status_overlay import StatusOverlay
from app.settings_dialog import SettingsDialog
from app.ui.window_selector import WindowSelectorWidget
from app.utils.windows import GlobalHotkeyFilter, is_windows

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


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Teams Freeze Monitor")
        self.resize(900, 720)

        self.config_store = ConfigStore()
        self.config = self.config_store.load()
        
        # Create monitor config from app config
        monitor_config = self._create_monitor_config()
        self.monitor = FreezeMonitor(monitor_config, self)
        self.freeze_overlay = FrozenOverlay()
        self.status_overlay = StatusOverlay()
        self._hotkey_filter: GlobalHotkeyFilter | None = None

        self._build_ui()
        self._connect_monitor()
        self._install_log_handler()
        self._install_hotkey()
        self.append_log("Application started")

    def _create_monitor_config(self) -> MonitorConfig:
        """Create MonitorConfig from AppConfig."""
        return MonitorConfig(
            target_hwnd=self.config.target_hwnd,
            monitor_index=self.config.monitor_index,
            capture_fps=self.config.capture_fps,
            analysis_interval_ms=self.config.analysis_interval_ms,
            freeze_dwell_frames=self.config.freeze_dwell_frames,
            recovery_dwell_frames=self.config.recovery_dwell_frames,
            max_accumulator=self.config.max_accumulator,
            increment_rate=self.config.increment_rate,
            decrement_rate=self.config.decrement_rate,
            frozen_threshold=self.config.frozen_threshold,
            active_threshold=self.config.active_threshold,
            cache_expiry_ms=self.config.cache_expiry_ms,
            calibration_frames=self.config.calibration_frames,
            conservative_multiplier=self.config.conservative_multiplier,
            click_through=self.config.click_through,
            stale_indicator=self.config.stale_indicator,
            roi_x=self.config.roi_x,
            roi_y=self.config.roi_y,
            roi_width=self.config.roi_width,
            roi_height=self.config.roi_height,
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

        # Toolbar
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

        # State panel
        state_box = QGroupBox("State")
        state_grid = QGridLayout(state_box)
        
        self.freeze_state_label = QLabel("PAUSED")
        self.freeze_state_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.overlay_state_label = QLabel("HIDDEN")
        self.calibration_label = QLabel("Not calibrated")
        self.calibration_progress = QProgressBar()
        self.calibration_progress.setRange(0, 100)
        self.calibration_progress.setValue(0)
        
        row = 0
        for name, widget in [
            ("Freeze State", self.freeze_state_label),
            ("Overlay State", self.overlay_state_label),
            ("Calibration", self.calibration_label),
            ("Progress", self.calibration_progress),
        ]:
            state_grid.addWidget(QLabel(name), row, 0)
            state_grid.addWidget(widget, row, 1)
            row += 1
        layout.addWidget(state_box)

        # Stats panel
        stats_box = QGroupBox("Statistics")
        stats_grid = QGridLayout(stats_box)
        self.stat_labels: dict[str, QLabel] = {}
        fields = [
            ("mad_score", "MAD Score"),
            ("accumulator", "Accumulator"),
            ("frames_captured", "Frames Captured"),
            ("frames_analyzed", "Frames Analyzed"),
            ("freeze_events", "Freeze Events"),
            ("recovery_events", "Recovery Events"),
            ("avg_mad_score", "Avg MAD Score"),
            ("cache_age_ms", "Cache Age (ms)"),
            ("calibrated", "Calibrated"),
        ]
        for idx, (key, label) in enumerate(fields):
            value = QLabel("")
            self.stat_labels[key] = value
            row = idx // 2
            col = (idx % 2) * 2
            stats_grid.addWidget(QLabel(label), row, col)
            stats_grid.addWidget(value, row, col + 1)
        layout.addWidget(stats_box)

        # Thresholds panel
        thresh_box = QGroupBox("Thresholds")
        thresh_grid = QGridLayout(thresh_box)
        self.frozen_thresh_label = QLabel("Auto")
        self.active_thresh_label = QLabel("Auto")
        thresh_grid.addWidget(QLabel("Frozen Threshold"), 0, 0)
        thresh_grid.addWidget(self.frozen_thresh_label, 0, 1)
        thresh_grid.addWidget(QLabel("Active Threshold"), 1, 0)
        thresh_grid.addWidget(self.active_thresh_label, 1, 1)
        layout.addWidget(thresh_box)

        # Log
        log_box = QGroupBox("Log")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        log_layout.addWidget(self.log_view)
        layout.addWidget(log_box, stretch=1)

    def _connect_monitor(self) -> None:
        self.monitor.state_changed.connect(self._on_state_changed)
        self.monitor.stats_updated.connect(self._on_stats_updated)
        self.monitor.log_message.connect(self.append_log)
        self.monitor.overlay_visibility_changed.connect(self._on_overlay_visibility)
        self.monitor.calibration_updated.connect(self._on_calibration_updated)
        self.monitor.frame_captured.connect(self._on_frame_captured)
        self.status_overlay.stop_requested.connect(self.stop_monitoring)
        self.status_overlay.start_requested.connect(self.start_monitoring)

    def _install_log_handler(self) -> None:
        self.log_emitter = LogEmitter()
        self.log_emitter.message.connect(self.append_log)
        self.log_handler = QTextEditLogHandler(self.log_emitter)
        logging.getLogger().addHandler(self.log_handler)

    def _install_hotkey(self) -> None:
        if not is_windows():
            return
        self._hotkey_filter = GlobalHotkeyFilter(self._emergency_hide_overlay)
        app = QApplication.instance()
        if app is not None and self._hotkey_filter.register():
            app.installNativeEventFilter(self._hotkey_filter)
            self.append_log("Emergency hotkey registered: Ctrl+Shift+F12")
        else:
            self.append_log("Emergency hotkey could not be registered")
    def start_monitoring(self) -> None:
        try:
            self.monitor.start()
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
        self.append_log("Monitoring stopped")

    def toggle_pause(self) -> None:
        paused = self.pause_button.text() == "Pause"
        self.monitor.pause(paused)
        self.pause_button.setText("Resume" if paused else "Pause")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            self.config = dialog.selected_config()
            self.config_store.save(self.config)
            self.monitor.configure(self._create_monitor_config())
            self.append_log("Settings saved")

    def _on_window_selected(self, hwnd: int) -> None:
        self.config.target_hwnd = hwnd
        self.monitor.configure(self._create_monitor_config())

    def _emergency_hide_overlay(self) -> None:
        self.append_log("Freeze overlay hidden by emergency hotkey")

    def _on_state_changed(self, snapshot) -> None:
        """Handle state snapshot from monitor."""
        self.freeze_state_label.setText(snapshot.freeze_state.value)
        self.overlay_state_label.setText(snapshot.overlay_state.value)
        
        # Update status overlay
        self.status_overlay.set_freeze_state(snapshot.freeze_state)
        self.status_overlay.set_overlay_state(snapshot.overlay_state)
        
        # Update colors based on state
        if snapshot.freeze_state.value == "FROZEN":
            self.freeze_state_label.setStyleSheet("font-weight: bold; font-size: 14px; color: #ef4444;")
        elif snapshot.freeze_state.value == "ACTIVE":
            self.freeze_state_label.setStyleSheet("font-weight: bold; font-size: 14px; color: #22c55e;")
        else:
            self.freeze_state_label.setStyleSheet("font-weight: bold; font-size: 14px; color: #f59e0b;")

    def _configure_status_overlay(self) -> None:
        """Configure the status indicator overlay on the target monitor."""
        try:
            from app.utils.monitor_utils import monitor_by_index
            monitor = monitor_by_index(self.config.monitor_index)
        except Exception as exc:
            self.append_log(f"Unable to position status indicator: {exc}")
            return
        
        # Configure status overlay
        self.status_overlay.configure(
            monitor,
            self.config.status_indicator_size if hasattr(self.config, 'status_indicator_size') else 18,
            self.config.status_indicator_margin if hasattr(self.config, 'status_indicator_margin') else 18,
            self.config.click_through,
            True,  # Always enabled when monitoring
        )
        self.status_overlay.set_monitoring(True)

    def _on_stats_updated(self, stats: dict) -> None:
        """Handle stats update from monitor."""
        self.stat_labels["mad_score"].setText(f"{stats.get('avg_mad_score', 0):.2f}")
        self.stat_labels["accumulator"].setText(f"{stats.get('accumulator', 0):.1f}")
        self.stat_labels["frames_captured"].setText(str(stats.get('frames_captured', 0)))
        self.stat_labels["frames_analyzed"].setText(str(stats.get('frames_analyzed', 0)))
        self.stat_labels["freeze_events"].setText(str(stats.get('freeze_events', 0)))
        self.stat_labels["recovery_events"].setText(str(stats.get('recovery_events', 0)))

        self.stat_labels["avg_mad_score"].setText(f"{stats.get('avg_mad_score', 0):.2f}")
        self.stat_labels["cache_age_ms"].setText(str(stats.get('cache_age_ms', '')))
        self.stat_labels["calibrated"].setText("Yes" if stats.get('calibrated', False) else "No")
        
        # Update thresholds
        frozen_t = stats.get('frozen_threshold')
        active_t = stats.get('active_threshold')
        self.frozen_thresh_label.setText(f"{frozen_t:.2f}" if frozen_t is not None else "Auto")
        self.active_thresh_label.setText(f"{active_t:.2f}" if active_t is not None else "Auto")

    def _on_calibration_updated(self, status: CalibrationStatus) -> None:
        self.calibration_progress.setValue(int(status.progress_percent))
        if status.is_calibrated:
            self.calibration_label.setText("Calibrated")
            self.calibration_label.setStyleSheet("color: #22c55e;")
        else:
            self.calibration_label.setText(f"Calibrating... {status.frames_collected}/{status.frames_needed}")
            self.calibration_label.setStyleSheet("color: #f59e0b;")

    def _on_frame_captured(self, image, timestamp: float) -> None:
        """Handle captured frame for overlay display."""
        pass  # Overlay handles its own frame display

    def _on_overlay_visibility(self, visible: bool) -> None:
        self.overlay_state_label.setText("VISIBLE" if visible else "HIDDEN")
        if visible:
            self.overlay_state_label.setStyleSheet("color: #ef4444;")
        else:
            self.overlay_state_label.setStyleSheet("color: #22c55e;")

    def append_log(self, message: str) -> None:
        self.log_view.append(message)

    def closeEvent(self, event) -> None:
        self.monitor.stop()
        self.freeze_overlay.close()
        self.status_overlay.close()
        if self._hotkey_filter is not None:
            app = QApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._hotkey_filter)
            self._hotkey_filter.unregister()
        logging.getLogger().removeHandler(self.log_handler)
        super().closeEvent(event)