from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QPushButton, QWidget

from app.core.state_machine import FreezeState, OverlayState
from app.utils.windows import exclude_from_capture


class StatusOverlay(QWidget):
    """Top-left status indicator with start/stop monitoring button."""
    stop_requested = Signal()
    start_requested = Signal()

    # Colors for freeze states
    STATE_COLORS = {
        FreezeState.ACTIVE: QColor("#22c55e"),      # Green - live
        FreezeState.FROZEN: QColor("#ef4444"),      # Red - frozen
        FreezeState.UNCERTAIN: QColor("#f59e0b"),   # Amber - uncertain
        OverlayState.HIDDEN: QColor("#6b7280"),     # Gray - hidden
        OverlayState.FROZEN_OVERLAY: QColor("#ef4444"),  # Red
        OverlayState.STALE_OVERLAY: QColor("#f97316"),   # Orange - stale
    }

    def __init__(self) -> None:
        super().__init__()
        self.freeze_state = FreezeState.UNCERTAIN
        self.overlay_state = OverlayState.HIDDEN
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
        
        # Handle both QRect (from capture stats) and MonitorInfo (from monitor_utils)
        if hasattr(monitor_rect, 'left') and callable(monitor_rect.left):
            # QRect
            x = monitor_rect.left() + self.margin_px
            y = monitor_rect.top() + self.margin_px
        else:
            # MonitorInfo or similar object with attributes
            x = monitor_rect.left + self.margin_px
            y = monitor_rect.top + self.margin_px
        
        self.move(x, y)
        if enabled:
            self.show()
            self.raise_()
            exclude_from_capture(self)
        else:
            self.hide()

    def set_freeze_state(self, state: FreezeState) -> None:
        self.freeze_state = state
        self.setToolTip(f"Freeze: {state.value}")
        self.update()

    def set_overlay_state(self, state: OverlayState) -> None:
        self.overlay_state = state
        self.update()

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
        
        # Use overlay state color if overlay is visible, otherwise freeze state
        if self.overlay_state != OverlayState.HIDDEN:
            color = self.STATE_COLORS.get(self.overlay_state, QColor("#6b7280"))
        else:
            color = self.STATE_COLORS.get(self.freeze_state, QColor("#6b7280"))
        
        painter.setBrush(color)
        inset = 3
        painter.drawEllipse(inset, inset, self.size_px, self.size_px)