from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import Qt, QRect, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.utils.windows import exclude_from_capture, is_windows, set_click_through

LOG = logging.getLogger(__name__)


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


def _monitor_physical_info(physical_rect: QRect):
    """Return (physical_monitor_rect, device_name, dpr) for the monitor
    containing the physical rect, or None on failure."""
    if not is_windows():
        return None
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT), wintypes.DWORD]
        user32.MonitorFromRect.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        rect = _RECT(physical_rect.x(), physical_rect.y(),
                     physical_rect.x() + physical_rect.width(),
                     physical_rect.y() + physical_rect.height())
        hmonitor = user32.MonitorFromRect(ctypes.byref(rect), 2)  # MONITOR_DEFAULTTONEAREST
        if not hmonitor:
            return None
        info = _MONITORINFOEXW()
        info.cb = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            return None
        dpr = 1.0
        try:
            shcore = ctypes.windll.shcore
            shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                ctypes.POINTER(ctypes.c_uint),
                                                ctypes.POINTER(ctypes.c_uint)]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
            dx = ctypes.c_uint(0)
            dy = ctypes.c_uint(0)
            if shcore.GetDpiForMonitor(hmonitor, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
                dpr = dx.value / 96.0
        except Exception:
            pass
        mon = QRect(info.rcMonitor.left, info.rcMonitor.top,
                    info.rcMonitor.right - info.rcMonitor.left,
                    info.rcMonitor.bottom - info.rcMonitor.top)
        return mon, info.szDevice, dpr
    except Exception:
        LOG.debug("Monitor physical info lookup failed", exc_info=True)
        return None


def _screen_name(screen) -> str:
    name = getattr(screen, "name", "")
    return name() if callable(name) else (name or "")


def _hypothesized_physical_rect(screen) -> QRect:
    """Physical rect implied by a Qt screen's logical geometry + DPR."""
    dpr = screen.devicePixelRatio() or 1.0
    g = screen.geometry()
    return QRect(round(g.x() * dpr), round(g.y() * dpr),
                 round(g.width() * dpr), round(g.height() * dpr))


def _select_screen(screens, mon_physical: QRect, device_name: str):
    """Pick the Qt screen corresponding to a Win32 physical monitor.

    Primary key: device name (note: QScreen.name() must be CALLED).
    Fallback: hypothesized physical origin/size (Qt names may be model
    strings that never match Win32 device names)."""
    for screen in screens:
        if _screen_name(screen) == device_name:
            return screen
    best = None
    best_score = None
    for screen in screens:
        hyp = _hypothesized_physical_rect(screen)
        dist = abs(hyp.x() - mon_physical.x()) + abs(hyp.y() - mon_physical.y())
        size_diff = abs(hyp.width() - mon_physical.width()) + abs(hyp.height() - mon_physical.height())
        score = dist * 10 + size_diff
        if best_score is None or score < best_score:
            best, best_score = screen, score
    return best


def _convert_relative(physical: QRect, screen, mon_physical: QRect, dpr: float) -> QRect:
    dpr = dpr or screen.devicePixelRatio() or 1.0
    origin = screen.geometry().topLeft()
    return QRect(
        origin.x() + round((physical.x() - mon_physical.x()) / dpr),
        origin.y() + round((physical.y() - mon_physical.y()) / dpr),
        max(1, round(physical.width() / dpr)),
        max(1, round(physical.height() / dpr)),
    )


def _physical_to_logical(physical: QRect) -> tuple[QRect, float]:
    """Convert a physical-pixel rect to Qt logical geometry for the
    monitor containing it, using that monitor's origin + DPR."""
    screens = QApplication.screens()
    if not screens:
        return physical, 1.0

    info = _monitor_physical_info(physical)
    if info is not None:
        mon_physical, device_name, dpr = info
        screen = _select_screen(screens, mon_physical, device_name)
        if screen is not None:
            sdpr = screen.devicePixelRatio() or dpr
            logical = _convert_relative(physical, screen, mon_physical, sdpr)
            LOG.debug("physical %s -> logical %s (screen=%r dpr=%s)",
                      physical.getCoords(), logical.getCoords(), _screen_name(screen), sdpr)
            return logical, sdpr

    # Fallback: pick the screen whose hypothesized physical rect contains
    # the rect center, then convert relative to its hypothesized origin.
    center = physical.center()
    for screen in screens:
        hyp = _hypothesized_physical_rect(screen)
        if hyp.contains(center):
            sdpr = screen.devicePixelRatio() or 1.0
            return _convert_relative(physical, screen, hyp, sdpr), sdpr

    primary = screens[0]
    dpr = primary.devicePixelRatio() or 1.0
    return (
        QRect(round(physical.x() / dpr), round(physical.y() / dpr),
              max(1, round(physical.width() / dpr)), max(1, round(physical.height() / dpr))),
        dpr,
    )


class FrozenOverlay(QWidget):
    """
    Window-covering overlay displaying the last valid Teams frame.

    Geometry is defined by the outer Teams window rectangle in physical
    pixels (the same rect used for capture). The stored frame is drawn
    1:1 over the Teams window. Display only — no detection logic here.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self._pixmap: Optional[QPixmap] = None
        self._visible = False
        self._physical_rect: Optional[QRect] = None
        self._dpr = 1.0
        self._click_through = True
        self._excluded = False
        self._test_mode = False

    @property
    def physical_rect(self) -> Optional[QRect]:
        return self._physical_rect

    def configure(self, physical_rect: QRect, click_through: bool = True) -> None:
        """Set the covered outer Teams window rect (physical pixels)."""
        self._click_through = bool(click_through)
        self.update_geometry(physical_rect)
        try:
            set_click_through(self, self._click_through)
        except Exception:
            LOG.debug("set_click_through failed", exc_info=True)

    def update_geometry(self, physical_rect: QRect) -> None:
        """Reposition/resize over a new Teams window rect (no rebuild)."""
        if self._physical_rect is not None and self._physical_rect == physical_rect:
            return
        self._physical_rect = QRect(physical_rect)
        logical, dpr = _physical_to_logical(physical_rect)
        self._dpr = dpr
        LOG.debug("FrozenOverlay geometry: physical=%s logical=%s dpr=%s",
                  physical_rect.getCoords(), logical.getCoords(), dpr)
        self.setGeometry(logical)
        if self._pixmap is not None:
            self._pixmap.setDevicePixelRatio(dpr)
        self.update()

    def show_frame(self, frame) -> None:
        """Display a stored Teams frame (QImage) 1:1 over the window."""
        self._test_mode = False
        pixmap = QPixmap.fromImage(frame)
        pixmap.setDevicePixelRatio(self._dpr)
        self._show_pixmap(pixmap)

    def show_test_pattern(self, physical_rect: QRect) -> None:
        """Display a synthetic high-visibility pattern over physical_rect.

        Overlay self-check that does not need Teams or freeze detection:
        if this pattern is not visible on the expected display, the problem
        is window placement/DPI/capture-affinity — not detection. Click the
        pattern to dismiss it early.
        """
        w = max(64, int(physical_rect.width()))
        h = max(64, int(physical_rect.height()))
        img = QImage(w, h, QImage.Format.Format_ARGB32)
        img.fill(QColor("#7c3aed"))
        painter = QPainter(img)
        try:
            tile = 48
            dark = QColor("#111827")
            light = QColor("#facc15")
            for y in range(0, h, tile):
                for x in range(0, w, tile):
                    painter.fillRect(x, y, tile, tile, dark if ((x // tile) + (y // tile)) % 2 == 0 else light)
            band_h = max(90, h // 6)
            painter.fillRect(0, h // 2 - band_h // 2, w, band_h, QColor("#dc2626"))
            painter.setPen(QColor("#ffffff"))
            font = QFont("Arial")
            font.setBold(True)
            font.setPixelSize(max(20, min(110, w // 10)))
            painter.setFont(font)
            painter.drawText(QRect(0, h // 2 - band_h // 2, w, band_h // 2 + 20),
                             Qt.AlignmentFlag.AlignCenter, "OVERLAY TEST")
            small = QFont("Arial")
            small.setPixelSize(max(12, min(36, w // 28)))
            painter.setFont(small)
            painter.drawText(
                QRect(0, h // 2 + 24, w, 60),
                Qt.AlignmentFlag.AlignCenter,
                f"physical rect: x={physical_rect.x()} y={physical_rect.y()} {w}x{h}",
            )
            painter.setPen(QPen(QColor("#facc15"), 10))
            painter.drawRect(5, 5, w - 10, h - 10)
        finally:
            painter.end()
        self.configure(physical_rect, click_through=False)
        self._test_mode = True
        pixmap = QPixmap.fromImage(img)
        pixmap.setDevicePixelRatio(self._dpr)
        LOG.info("FrozenOverlay TEST PATTERN requested for physical rect %s", physical_rect.getCoords())
        self._show_pixmap(pixmap)

    def _show_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self._visible = True
        if not self._excluded:
            self._excluded = exclude_from_capture(self)
            if not self._excluded:
                LOG.warning("Overlay capture exclusion unavailable")
        self.show()
        self.raise_()
        self.update()
        LOG.info(
            "FrozenOverlay shown: physical=%s geometry=%s dpr=%s excluded=%s test=%s",
            self._physical_rect.getCoords() if self._physical_rect is not None else None,
            self.geometry().getCoords(), self._dpr, self._excluded, self._test_mode,
        )
        QTimer.singleShot(0, self._log_after_show)

    def _log_after_show(self) -> None:
        try:
            screen = QApplication.screenAt(self.geometry().center())
            LOG.info(
                "FrozenOverlay after show: widget_visible=%s geometry=%s screen=%s",
                self.isVisible(), self.geometry().getCoords(),
                _screen_name(screen) if screen is not None else "None",
            )
        except Exception:
            LOG.debug("FrozenOverlay after-show check failed", exc_info=True)

    def hide_overlay(self) -> None:
        if self._visible:
            self._visible = False
            self._test_mode = False
            self._pixmap = None
            self.hide()

    def mousePressEvent(self, event) -> None:
        if self._test_mode:
            LOG.info("FrozenOverlay test pattern dismissed by click")
            self.hide_overlay()
            event.accept()
            return
        super().mousePressEvent(event)

    def is_visible(self) -> bool:  # noqa: D102 - kept name from previous API
        return self._visible

    def paintEvent(self, event) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)
