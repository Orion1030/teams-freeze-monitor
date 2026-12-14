from __future__ import annotations

from copy import deepcopy

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QSpinBox,
    QVBoxLayout,
)

from app.models.app_config import AppConfig
from app.ui.window_selector import WindowSelectorWidget
from app.utils.monitor_utils import enumerate_monitors


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teams Freeze Monitor Settings")
        self.resize(480, 320)
        self.config = deepcopy(config)

        form = QFormLayout()

        self.window_selector = WindowSelectorWidget()
        self.window_selector.window_selected.connect(self._on_window_selected)
        if self.config.target_hwnd:
            self.window_selector._selected_hwnd = self.config.target_hwnd
            self.window_selector._update_display()
        form.addRow("Target Window", self.window_selector)

        # Fallback monitor (used when no target window is selected, and for
        # positioning the status indicator).
        self.monitor_combo = QComboBox()
        try:
            for monitor in enumerate_monitors():
                if monitor.is_virtual:
                    continue
                self.monitor_combo.addItem(monitor.label, monitor.index)
        except Exception:
            self.monitor_combo.addItem("Monitor 1 (unavailable)", 1)
        idx = self.monitor_combo.findData(self.config.monitor_index)
        if idx >= 0:
            self.monitor_combo.setCurrentIndex(idx)
        form.addRow("Monitor (fallback)", self.monitor_combo)

        self.capture_fps = QSpinBox()
        self.capture_fps.setRange(1, 30)
        self.capture_fps.setValue(self.config.capture_fps)
        self.capture_fps.setSuffix(" FPS")
        form.addRow("Capture FPS", self.capture_fps)

        self.analysis_interval = QSpinBox()
        self.analysis_interval.setRange(50, 1000)
        self.analysis_interval.setSingleStep(50)
        self.analysis_interval.setValue(self.config.analysis_interval_ms)
        self.analysis_interval.setSuffix(" ms")
        form.addRow("Analysis Interval", self.analysis_interval)

        self.freeze_threshold = QDoubleSpinBox()
        self.freeze_threshold.setRange(0.0, 255.0)
        self.freeze_threshold.setDecimals(2)
        self.freeze_threshold.setSingleStep(0.5)
        self.freeze_threshold.setValue(self.config.freeze_threshold)
        form.addRow("Freeze Threshold (below = stagnant)", self.freeze_threshold)

        self.recovery_threshold = QDoubleSpinBox()
        self.recovery_threshold.setRange(0.0, 255.0)
        self.recovery_threshold.setDecimals(2)
        self.recovery_threshold.setSingleStep(0.5)
        self.recovery_threshold.setValue(self.config.recovery_threshold)
        form.addRow("Recovery Threshold (above = motion)", self.recovery_threshold)

        self.buffer_limit = QSpinBox()
        self.buffer_limit.setRange(4, 60)
        self.buffer_limit.setValue(self.config.buffer_limit)
        self.buffer_limit.setSuffix(" frames")
        form.addRow("Frame Buffer Limit", self.buffer_limit)

        self.click_through = QCheckBox("Click-through freeze overlay")
        self.click_through.setChecked(self.config.click_through)
        form.addRow(self.click_through)

        self.status_size = QSpinBox()
        self.status_size.setRange(8, 64)
        self.status_size.setValue(self.config.status_indicator_size)
        self.status_size.setSuffix(" px")
        form.addRow("Status Indicator Size", self.status_size)

        self.status_margin = QSpinBox()
        self.status_margin.setRange(0, 100)
        self.status_margin.setValue(self.config.status_indicator_margin)
        self.status_margin.setSuffix(" px")
        form.addRow("Status Indicator Margin", self.status_margin)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _on_window_selected(self, hwnd: int) -> None:
        self.config.target_hwnd = hwnd

    def _apply_to_config(self) -> None:
        if self.window_selector.get_selected_hwnd():
            self.config.target_hwnd = self.window_selector.get_selected_hwnd()
        monitor_data = self.monitor_combo.currentData()
        if monitor_data is not None:
            self.config.monitor_index = int(monitor_data)
        self.config.capture_fps = self.capture_fps.value()
        self.config.analysis_interval_ms = self.analysis_interval.value()
        self.config.freeze_threshold = self.freeze_threshold.value()
        self.config.recovery_threshold = self.recovery_threshold.value()
        self.config.buffer_limit = self.buffer_limit.value()
        self.config.click_through = self.click_through.isChecked()
        self.config.status_indicator_size = self.status_size.value()
        self.config.status_indicator_margin = self.status_margin.value()
        self.config.clamp()

    def accept(self) -> None:
        self._apply_to_config()
        super().accept()

    def selected_config(self) -> AppConfig:
        return self.config
