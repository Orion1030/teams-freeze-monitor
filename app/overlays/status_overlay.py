from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QPushButton, QWidget

from app.core.monitor import MonitorStatus
from app.utils.windows import exclude_from_capture


class StatusOverlay(QWidget):
    """Top-left status indicator with start/stop monitoring button."""

    stop_requested = Signal()
    start_requested = Signal()

    STATE_COLORS = {
        MonitorStatus.ACTIVE: QColor("#22c55e"),      # Green - live
        MonitorStatus.FROZEN: QColor("#ef4444"),      # Red - frozen
        MonitorStatus.UNCERTAIN: QColor("#f59e0b"),   # Amber - uncertain
        MonitorStatus.RECOVERING: QColor("#f59e0b"),  # Amber - recovering
    }

    def __init__(self) -> None:
        super().__init__()
        self.status = MonitorStatus.UNCERTAIN
        self._monitoring = False
        self.size_px = 18
        self.margin_px = 18
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.stop_button = QPushButton("\u25B6", self)  # Play triangle
        self.stop_button.setFlat(True)
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setStyleSheet(
            "QPushButton { background: rgba(0,0,0,170); color: #22c55e;"
            " border: none; border-radius: 6px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background: rgba(0,0,0,220); }"
        )
        self.stop_button.clicked.connect(self._on_button_clicked)
        self._update_button()

    def configure(
        self,
        monitor_rect,
        size_px: int,
        margin_px: int,
        click_through: bool,
        enabled: bool,
    ) -> None:
        # The status indicator stays interactive regardless of the overlay
        # click-through setting so the stop button is always clickable.
        del click_through
        self.size_px = max(8, size_px)
        self.margin_px = max(0, margin_px)
        cell = self.size_px + 6
        self.setFixedSize(cell * 2, cell)
        self.stop_button.setGeometry(cell, 0, cell, cell)

        if hasattr(monitor_rect, "left") and callable(monitor_rect.left):
            x = monitor_rect.left() + self.margin_px
            y = monitor_rect.top() + self.margin_px
        else:
            x = monitor_rect.left + self.margin_px
            y = monitor_rect.top + self.margin_px

        self.move(x, y)
        if enabled:
            self.show()
            self.raise_()
            exclude_from_capture(self)
        else:
            self.hide()

    def set_status(self, status: MonitorStatus) -> None:
        self.status = status
        self.setToolTip(f"Status: {status.value}")
        self.update()

    # Backwards-friendly alias
    def set_freeze_state(self, state: MonitorStatus) -> None:
        self.set_status(state)

    def set_monitoring(self, active: bool) -> None:
        self._monitoring = active
        self._update_button()

    def _update_button(self) -> None:
        if self._monitoring:
            self.stop_button.setText("\u25A0")  # Stop square
            self.stop_button.setToolTip("Stop monitoring")
            self.stop_button.setStyleSheet(
                "QPushButton { background: rgba(0,0,0,170); color: #ef4444;"
                " border: none; border-radius: 6px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background: rgba(0,0,0,220); color: #ff5b5b; }"
            )
        else:
            self.stop_button.setText("\u25B6")  # Play triangle
            self.stop_button.setToolTip("Start monitoring")
            self.stop_button.setStyleSheet(
                "QPushButton { background: rgba(0,0,0,170); color: #22c55e;"
                " border: none; border-radius: 6px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background: rgba(0,0,0,220); color: #4ade80; }"
            )

    def _on_button_clicked(self) -> None:
        if self._monitoring:
            self.stop_requested.emit()
        else:
            self.start_requested.emit()

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        color = self.STATE_COLORS.get(self.status, QColor("#6b7280")) if self._monitoring else QColor("#6b7280")
        painter.setBrush(color)
        inset = 3
        painter.drawEllipse(inset, inset, self.size_px, self.size_px)
