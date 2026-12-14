from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import Qt, QRect, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.utils.windows import (
    exclude_from_capture,
    is_windows,
    set_click_through,
    set_window_physical_rect,
    window_diagnostics,
)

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
    # Prefer the screen whose hypothesized physical rect contains the
    # monitor center (robust when names never match and origins are
    # virtualized differently per display).
    center = mon_physical.center()
    for screen in screens:
        if _hypothesized_physical_rect(screen).contains(center):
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
        # NOTE: deliberately NO WA_TranslucentBackground. The painted frame
        # is fully opaque, and per-pixel-alpha layered windows combined with
        # WDA_EXCLUDEFROMCAPTURE fail to composite (invisible overlay) on
        # some laptop GPU/driver + Windows MPO stacks — while Qt/Win32 still
        # report the window visible at the correct rect. An opaque window
        # takes the standard affinity-exclusion path.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self._pixmap: Optional[QPixmap] = None
        self._visible = False
        self._physical_rect: Optional[QRect] = None
        self._dpr = 1.0
        self._click_through = True
        self._excluded = False
        self._test_mode = False
        # Diagnostic aid: draw a magenta border around the frozen frame so
        # overlay visibility is unambiguous (frame content can look
        # identical to the frozen Teams window underneath).
        self.diagnostic_border = False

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
        # Authoritative placement in physical pixels (bypasses any Qt
        # logical-conversion error on scaled/secondary displays).
        set_window_physical_rect(self, physical_rect)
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

        Diagnostic design: this pattern uses the PRODUCTION window setup
        (opaque window + WDA_EXCLUDEFROMCAPTURE applied). If the pattern is
        visible, the real frozen overlay will be too. (An earlier revision
        skipped exclusion and appeared on a laptop where the production
        overlay did not — affinity-excluded layered windows were the cause;
        the overlay is now opaque to avoid that path.)
        """
        physical_rect = self._on_screen_fallback(physical_rect)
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
        LOG.info(
            "FrozenOverlay TEST PATTERN requested for physical rect %s "
            "(production-identical: opaque window + capture exclusion ON)",
            physical_rect.getCoords(),
        )
        self._show_pixmap(pixmap, exclude=True)

    @staticmethod
    def _on_screen_fallback(physical_rect: QRect) -> QRect:
        """Return physical_rect if it intersects a real (physical) monitor,
        else a centered rect on the primary monitor. Guards against
        virtualized/garbage coordinates putting the test pattern off-screen."""
        try:
            from app.utils.monitor_utils import enumerate_monitors

            monitors = [m for m in enumerate_monitors() if not m.is_virtual]
            if not monitors:
                return physical_rect
            for monitor in monitors:
                mon_rect = QRect(monitor.left, monitor.top, monitor.width, monitor.height)
                if physical_rect.intersects(mon_rect):
                    return physical_rect
            primary = monitors[0]
            LOG.warning(
                "Test pattern rect %s intersects no physical monitor; "
                "falling back to center of monitor %d",
                physical_rect.getCoords(), primary.index,
            )
            return QRect(
                primary.left + primary.width // 5,
                primary.top + primary.height // 5,
                primary.width * 3 // 5,
                primary.height * 3 // 5,
            )
        except Exception:
            LOG.debug("On-screen fallback check failed", exc_info=True)
            return physical_rect

    def _show_pixmap(self, pixmap: QPixmap, exclude: bool = True) -> None:
        self._pixmap = pixmap
        self._visible = True
        if exclude and not self._excluded:
            self._excluded = exclude_from_capture(self)
            if not self._excluded:
                LOG.warning("Overlay capture exclusion unavailable")
        self.show()
        self.raise_()
        if self._physical_rect is not None:
            set_window_physical_rect(self, self._physical_rect)
        self.update()
        LOG.info(
            "FrozenOverlay shown: physical=%s geometry=%s dpr=%s excluded=%s test=%s "
            "pixmap_null=%s pixmap_size=%s",
            self._physical_rect.getCoords() if self._physical_rect is not None else None,
            self.geometry().getCoords(), self._dpr, self._excluded, self._test_mode,
            pixmap.isNull(), (pixmap.width(), pixmap.height()),
        )
        QTimer.singleShot(0, self._log_after_show)

    def _log_after_show(self) -> None:
        try:
            screen = QApplication.screenAt(self.geometry().center())
            LOG.info(
                "FrozenOverlay after show: widget_visible=%s geometry=%s screen=%s win32=%s",
                self.isVisible(), self.geometry().getCoords(),
                _screen_name(screen) if screen is not None else "None",
                window_diagnostics(self),
            )
        except Exception:
            LOG.debug("FrozenOverlay after-show check failed", exc_info=True)

    def hide_overlay(self) -> None:
        if self._visible:
            self._visible = False
            self._test_mode = False
            self._pixmap = None
            self.hide()

    def nativeEvent(self, eventType, message):
        """Click-through via hit-test, not window styles.

        Returning HTTRANSPARENT for WM_NCHITTEST lets mouse input fall
        through to the Teams window below while WS_EX_LAYERED stays clear
        (layered + capture-excluded windows are invisible on some GPU
        stacks). Inert when click-through is disabled (e.g. test pattern,
        so it can be clicked to dismiss).
        """
        if self._click_through:
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0084:  # WM_NCHITTEST
                    return True, -1  # HTTRANSPARENT
            except Exception:
                LOG.debug("WM_NCHITTEST handling failed", exc_info=True)
        return super().nativeEvent(eventType, message)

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
        if self.diagnostic_border:
            painter.setPen(QPen(QColor("#ff00ff"), 6))
            painter.drawRect(self.rect().adjusted(3, 3, -3, -3))
