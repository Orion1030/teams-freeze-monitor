from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QDialog

from app.utils.monitor_utils import MonitorInfo
from app.utils.windows import focus_window


class RegionPicker(QDialog):
    """Full-monitor translucent modal dialog that lets the user drag a
    rectangle with a crosshair cursor to choose the OCR region.

    Run with ``exec()``; the chosen monitor-relative region (``x``, ``y``,
    ``width``, ``height``) is available in ``self.result_region`` afterwards,
    or ``None`` if the selection was cancelled.
    """

    MIN_SIZE = 8

    def __init__(self, monitor: MonitorInfo) -> None:
        super().__init__()
        self.monitor = monitor
        self.result_region: dict[str, int] | None = None
        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(monitor.left, monitor.top, monitor.width, monitor.height)

        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._esc_shortcut.activated.connect(self._cancel)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._grab_focus()

    def _grab_focus(self) -> None:
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        focus_window(self)

    def _cancel(self) -> None:
        self.result_region = None
        self.reject()

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        rect = self._selection_rect()
        self._origin = None
        self._current = None
        self.update()
        if rect.width() < self.MIN_SIZE or rect.height() < self.MIN_SIZE:
            self.result_region = None
            self.reject()
            return
        self.result_region = {
            "x": rect.x(),
            "y": rect.y(),
            "width": rect.width(),
            "height": rect.height(),
        }
        self.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 110))
        rect = self._selection_rect()
        if not rect.isNull():
            painter.fillRect(rect, QColor(34, 197, 94, 60))
            painter.setPen(QPen(QColor("#22c55e"), 2))
            painter.drawRect(rect)