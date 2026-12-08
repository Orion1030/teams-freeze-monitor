from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from app.utils.monitor_utils import MonitorInfo
from app.utils.windows import exclude_from_capture, set_click_through


LOG = logging.getLogger(__name__)


class FreezeOverlay(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
        self.capture_excluded = False
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setStyleSheet("background: black;")

    def show_image(self, image: QImage, monitor: MonitorInfo, click_through: bool) -> None:
        self._pixmap = QPixmap.fromImage(image.copy())
        self.setGeometry(monitor.left, monitor.top, monitor.width, monitor.height)
        self.show()
        self.raise_()
        self.capture_excluded = exclude_from_capture(self)
        set_click_through(self, click_through)
        self.update()
        if not self.capture_excluded:
            LOG.warning("Overlay capture exclusion is unavailable; temporary-hide fallback will be used.")

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._pixmap is None or self._pixmap.isNull():
            return
        scaled = self._pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        x = (self.width() - scaled.width()) // 2
        y = (self.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)

