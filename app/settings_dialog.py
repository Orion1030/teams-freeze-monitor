from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.app_config import AppConfig, DetectionPattern
from app.ui.window_selector import WindowSelectorWidget


class PatternTable(QWidget):
    def __init__(self, title: str, patterns: list[DetectionPattern]) -> None:
        super().__init__()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Enabled", "Regex", "Case", "Pattern"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)

        add_button = QPushButton("Add")
        remove_button = QPushButton("Remove")
        add_button.clicked.connect(self.add_row)
        remove_button.clicked.connect(self.remove_selected)

        buttons = QHBoxLayout()
        buttons.addWidget(add_button)
        buttons.addWidget(remove_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(title))
        layout.addWidget(self.table)
        layout.addLayout(buttons)

        for pattern in patterns:
            self.add_row(pattern)

    def add_row(self, pattern: DetectionPattern | None = None) -> None:
        pattern = pattern or DetectionPattern(text="")
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, checked in enumerate((pattern.enabled, pattern.is_regex, pattern.case_sensitive)):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.table.setItem(row, col, item)
        self.table.setItem(row, 3, QTableWidgetItem(pattern.text))

    def remove_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)

    def patterns(self) -> list[DetectionPattern]:
        values: list[DetectionPattern] = []
        for row in range(self.table.rowCount()):
            text_item = self.table.item(row, 3)
            text = text_item.text().strip() if text_item else ""
            if not text:
                continue
            values.append(
                DetectionPattern(
                    text=text,
                    enabled=self.table.item(row, 0).checkState() == Qt.CheckState.Checked,
                    is_regex=self.table.item(row, 1).checkState() == Qt.CheckState.Checked,
                    case_sensitive=self.table.item(row, 2).checkState() == Qt.CheckState.Checked,
                )
            )
        return values


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teams Freeze Monitor Settings")
        self.resize(800, 600)
        self.config = deepcopy(config)

        tabs = QTabWidget()
        tabs.addTab(self._capture_tab(), "Capture")
        tabs.addTab(self._analysis_tab(), "Analysis")
        tabs.addTab(self._overlay_tab(), "Overlay")
        tabs.addTab(self._detection_tab(), "Patterns")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply_to_config)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    def _capture_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        # Window selector
        self.window_selector = WindowSelectorWidget()
        self.window_selector.window_selected.connect(self._on_window_selected)
        if self.config.target_hwnd:
            self.window_selector._selected_hwnd = self.config.target_hwnd
            self.window_selector._update_display()
        form.addRow("Target Window", self.window_selector)

        # Fallback monitor
        self.monitor_combo = QComboBox()
        # Populate with monitors
        try:
            from app.utils.monitor_utils import enumerate_monitors
            for monitor in enumerate_monitors():
                if not monitor.is_virtual:
                    self.monitor_combo.addItem(monitor.label, monitor.index)
            current = self.monitor_combo.findData(self.config.monitor_index)
            self.monitor_combo.setCurrentIndex(max(0, current))
        except Exception:
            pass
        form.addRow("Fallback Monitor", self.monitor_combo)

        # Capture FPS
        self.capture_fps = QSpinBox()
        self.capture_fps.setRange(1, 60)
        self.capture_fps.setValue(self.config.capture_fps)
        form.addRow("Capture FPS", self.capture_fps)

        # Performance profile
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(["Ultra Lightweight", "Balanced", "Responsive"])
        self.profile_combo.setCurrentText(getattr(self.config, 'performance_profile', 'Balanced'))
        self.profile_combo.currentTextChanged.connect(self._profile_changed)
        form.addRow("Performance Profile", self.profile_combo)

        return page

    def _analysis_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        # Analysis interval
        self.analysis_interval = QSpinBox()
        self.analysis_interval.setRange(50, 1000)
        self.analysis_interval.setSingleStep(50)
        self.analysis_interval.setValue(self.config.analysis_interval_ms)
        self.analysis_interval.setSuffix(" ms")
        form.addRow("Analysis Interval", self.analysis_interval)

        # Freeze dwell frames
        self.freeze_dwell = QSpinBox()
        self.freeze_dwell.setRange(1, 60)
        self.freeze_dwell.setValue(self.config.freeze_dwell_frames)
        self.freeze_dwell.setSuffix(" frames")
        form.addRow("Freeze Dwell Frames", self.freeze_dwell)

        # Recovery dwell frames
        self.recovery_dwell = QSpinBox()
        self.recovery_dwell.setRange(1, 60)
        self.recovery_dwell.setValue(self.config.recovery_dwell_frames)
        self.recovery_dwell.setSuffix(" frames")
        form.addRow("Recovery Dwell Frames", self.recovery_dwell)

        # Accumulator settings
        acc_group = QGroupBox("Accumulator Settings")
        acc_form = QFormLayout(acc_group)

        self.max_accumulator = QDoubleSpinBox()
        self.max_accumulator.setRange(10, 1000)
        self.max_accumulator.setValue(self.config.max_accumulator)
        acc_form.addRow("Max Accumulator", self.max_accumulator)

        self.increment_rate = QDoubleSpinBox()
        self.increment_rate.setRange(0.1, 50)
        self.increment_rate.setSingleStep(0.5)
        self.increment_rate.setValue(self.config.increment_rate)
        acc_form.addRow("Increment Rate (frozen)", self.increment_rate)

        self.decrement_rate = QDoubleSpinBox()
        self.decrement_rate.setRange(0.1, 50)
        self.decrement_rate.setSingleStep(0.5)
        self.decrement_rate.setValue(self.config.decrement_rate)
        acc_form.addRow("Decrement Rate (active)", self.decrement_rate)

        form.addRow(acc_group)

        # Thresholds (optional override)
        thresh_group = QGroupBox("Threshold Override (optional, leave empty for auto-calibration)")
        thresh_form = QFormLayout(thresh_group)

        self.frozen_threshold = QDoubleSpinBox()
        self.frozen_threshold.setRange(0, 100)
        self.frozen_threshold.setDecimals(2)
        self.frozen_threshold.setSpecialValueText("Auto (calibrated)")
        if self.config.frozen_threshold is not None:
            self.frozen_threshold.setValue(self.config.frozen_threshold)
        else:
            self.frozen_threshold.setValue(0)
        thresh_form.addRow("Frozen Threshold", self.frozen_threshold)

        self.active_threshold = QDoubleSpinBox()
        self.active_threshold.setRange(0, 100)
        self.active_threshold.setDecimals(2)
        self.active_threshold.setSpecialValueText("Auto (calibrated)")
        if self.config.active_threshold is not None:
            self.active_threshold.setValue(self.config.active_threshold)
        else:
            self.active_threshold.setValue(0)
        thresh_form.addRow("Active Threshold", self.active_threshold)

        form.addRow(thresh_group)

        # Calibration settings
        cal_group = QGroupBox("Calibration")
        cal_form = QFormLayout(cal_group)

        self.calibration_frames = QSpinBox()
        self.calibration_frames.setRange(10, 300)
        self.calibration_frames.setValue(self.config.calibration_frames)
        self.calibration_frames.setSuffix(" frames")
        cal_form.addRow("Calibration Frames", self.calibration_frames)

        self.conservative_multiplier = QDoubleSpinBox()
        self.conservative_multiplier.setRange(1.0, 10.0)
        self.conservative_multiplier.setSingleStep(0.5)
        self.conservative_multiplier.setValue(self.config.conservative_multiplier)
        cal_form.addRow("Conservative Multiplier", self.conservative_multiplier)

        form.addRow(cal_group)

        # ROI settings
        roi_group = QGroupBox("Region of Interest (relative 0-1)")
        roi_form = QFormLayout(roi_group)

        self.roi_x = QDoubleSpinBox()
        self.roi_x.setRange(0, 1)
        self.roi_x.setDecimals(3)
        self.roi_x.setSingleStep(0.05)
        self.roi_x.setValue(self.config.roi_x)
        roi_form.addRow("X", self.roi_x)

        self.roi_y = QDoubleSpinBox()
        self.roi_y.setRange(0, 1)
        self.roi_y.setDecimals(3)
        self.roi_y.setSingleStep(0.05)
        self.roi_y.setValue(self.config.roi_y)
        roi_form.addRow("Y", self.roi_y)

        self.roi_width = QDoubleSpinBox()
        self.roi_width.setRange(0.01, 1)
        self.roi_width.setDecimals(3)
        self.roi_width.setSingleStep(0.05)
        self.roi_width.setValue(self.config.roi_width)
        roi_form.addRow("Width", self.roi_width)

        self.roi_height = QDoubleSpinBox()
        self.roi_height.setRange(0.01, 1)
        self.roi_height.setDecimals(3)
        self.roi_height.setSingleStep(0.05)
        self.roi_height.setValue(self.config.roi_height)
        roi_form.addRow("Height", self.roi_height)

        form.addRow(roi_group)

        return page

    def _overlay_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.click_through = QCheckBox("Click-through overlay")
        self.click_through.setChecked(self.config.click_through)
        form.addRow(self.click_through)

        self.stale_indicator = QCheckBox("Show stale frame indicator")
        self.stale_indicator.setChecked(self.config.stale_indicator)
        form.addRow(self.stale_indicator)

        self.cache_expiry = QSpinBox()
        self.cache_expiry.setRange(5000, 300000)
        self.cache_expiry.setSingleStep(5000)
        self.cache_expiry.setValue(self.config.cache_expiry_ms)
        self.cache_expiry.setSuffix(" ms")
        form.addRow("Cache Expiry", self.cache_expiry)

        return page

    def _detection_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.disconnect_table = PatternTable(
            "Disconnection patterns", self.config.disconnection_patterns
        )
        self.recovery_table = PatternTable("Recovery patterns", self.config.recovery_patterns)
        layout.addWidget(self.disconnect_table)
        layout.addWidget(self.recovery_table)
        return page

    def _on_window_selected(self, hwnd: int) -> None:
        self.config.target_hwnd = hwnd

    def _profile_changed(self, name: str) -> None:
        profile = AppConfig()
        profile.apply_profile(name)
        self.analysis_interval.setValue(profile.analysis_interval_ms)
        self.freeze_dwell.setValue(profile.freeze_dwell_frames)
        self.recovery_dwell.setValue(profile.recovery_dwell_frames)

    def _apply_to_config(self) -> None:
        # Window selection
        if self.window_selector.get_selected_hwnd():
            self.config.target_hwnd = self.window_selector.get_selected_hwnd()
        self.config.monitor_index = int(self.monitor_combo.currentData())
        self.config.capture_fps = self.capture_fps.value()
        self.config.analysis_interval_ms = self.analysis_interval.value()
        self.config.freeze_dwell_frames = self.freeze_dwell.value()
        self.config.recovery_dwell_frames = self.recovery_dwell.value()
        self.config.max_accumulator = self.max_accumulator.value()
        self.config.increment_rate = self.increment_rate.value()
        self.config.decrement_rate = self.decrement_rate.value()
        
        # Thresholds
        self.config.frozen_threshold = (
            self.frozen_threshold.value() if self.frozen_threshold.value() > 0 else None
        )
        self.config.active_threshold = (
            self.active_threshold.value() if self.active_threshold.value() > 0 else None
        )
        
        # Calibration
        self.config.calibration_frames = self.calibration_frames.value()
        self.config.conservative_multiplier = self.conservative_multiplier.value()
        
        # ROI
        self.config.roi_x = self.roi_x.value()
        self.config.roi_y = self.roi_y.value()
        self.config.roi_width = self.roi_width.value()
        self.config.roi_height = self.roi_height.value()
        
        # Overlay
        self.config.click_through = self.click_through.isChecked()
        self.config.stale_indicator = self.stale_indicator.isChecked()
        self.config.cache_expiry_ms = self.cache_expiry.value()
        
        # Patterns
        self.config.disconnection_patterns = self.disconnect_table.patterns()
        self.config.recovery_patterns = self.recovery_table.patterns()
        
        self.config.clamp()

    def accept(self) -> None:
        self._apply_to_config()
        super().accept()

    def selected_config(self) -> AppConfig:
        return self.config