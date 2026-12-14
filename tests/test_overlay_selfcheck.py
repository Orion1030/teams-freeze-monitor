import ctypes
import types
import unittest
from ctypes import wintypes

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from app.main_window import MainWindow
from app.overlays.frozen_overlay import FrozenOverlay
from app.overlays.status_overlay import StatusOverlay
from app.utils.windows import (
    enable_per_monitor_dpi_v2,
    is_windows,
    process_dpi_awareness,
    set_click_through,
    set_window_physical_rect,
    window_coord_scale,
    window_diagnostics,
)

_app = QApplication.instance() or QApplication([])


class FrozenOverlayTestPatternTests(unittest.TestCase):
    def test_show_test_pattern_visible_with_pixmap(self):
        overlay = FrozenOverlay()
        try:
            rect = QRect(0, 0, 320, 200)
            overlay.show_test_pattern(rect)
            self.assertTrue(overlay.is_visible())
            self.assertTrue(overlay.isVisible())
            self.assertIsNotNone(overlay._pixmap)
            self.assertFalse(overlay._pixmap.isNull())
            self.assertEqual(overlay.physical_rect, rect)
            self.assertTrue(overlay._test_mode)
            overlay.hide_overlay()
            self.assertFalse(overlay.is_visible())
            self.assertFalse(overlay._test_mode)
        finally:
            overlay.close()


class StatusOverlayPlacementTests(unittest.TestCase):
    def test_configure_with_physical_monitor_shows_indicator(self):
        overlay = StatusOverlay()
        try:
            monitor = types.SimpleNamespace(left=0, top=0, width=1920, height=1080)
            overlay.configure(monitor, 18, 18, True, True)
            self.assertTrue(overlay.isVisible())
            self.assertGreaterEqual(overlay.geometry().width(), 16)
            self.assertGreaterEqual(overlay.geometry().height(), 8)
        finally:
            overlay.close()


class MainWindowTestOverlayTests(unittest.TestCase):
    def test_test_overlay_button_shows_pattern(self):
        window = MainWindow()
        try:
            window._test_overlay()
            self.assertIsNotNone(window._test_overlay_widget)
            self.assertTrue(window._test_overlay_widget.is_visible())
            window._hide_test_overlay()
            self.assertFalse(window._test_overlay_widget.is_visible())
        finally:
            window.close()


class DpiAwarenessTests(unittest.TestCase):
    def test_process_dpi_awareness_returns_label(self):
        label = process_dpi_awareness()
        self.assertIsInstance(label, str)
        self.assertTrue(label)

    def test_enable_per_monitor_dpi_v2_returns_bool(self):
        self.assertIsInstance(enable_per_monitor_dpi_v2(), bool)

    def test_window_coord_scale_positive(self):
        self.assertGreater(window_coord_scale(), 0.0)

    def test_window_diagnostics_for_shown_widget(self):
        widget = QWidget()
        try:
            widget.show()
            _app.processEvents()
            diag = window_diagnostics(widget)
            if not diag:
                self.skipTest("window_diagnostics unavailable (offscreen platform?)")
            self.assertEqual(set(diag), {"visible", "rect", "exstyle"})
            self.assertTrue(diag["visible"])
        finally:
            widget.close()

    def test_set_window_physical_rect_matches_win32(self):
        widget = QWidget()
        try:
            widget.show()
            _app.processEvents()
            physical = QRect(30, 20, 240, 120)
            if not set_window_physical_rect(widget, physical):
                self.skipTest("SetWindowPos unavailable (offscreen platform?)")
            scale = window_coord_scale() or 1.0
            rect = wintypes.RECT()
            if not ctypes.windll.user32.GetWindowRect(int(widget.winId()), ctypes.byref(rect)):
                self.skipTest("GetWindowRect unavailable (offscreen platform?)")
            self.assertEqual(rect.left, round(physical.x() / scale))
            self.assertEqual(rect.top, round(physical.y() / scale))
            self.assertEqual(rect.right - rect.left, max(1, round(physical.width() / scale)))
            self.assertEqual(rect.bottom - rect.top, max(1, round(physical.height() / scale)))
        finally:
            widget.close()


class ClickThroughTests(unittest.TestCase):
    def _require_real_window(self, widget) -> int:
        if not is_windows():
            self.skipTest("Windows-only")
        hwnd = int(widget.winId())
        rect = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            self.skipTest("GetWindowRect unavailable (offscreen platform?)")
        return hwnd

    def _exstyle(self, hwnd: int) -> int:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_uint32
        return int(user32.GetWindowLongW(hwnd, -20))  # GWL_EXSTYLE

    def test_no_layered_bits_after_set_click_through(self):
        widget = QWidget()
        try:
            widget.show()
            _app.processEvents()
            hwnd = self._require_real_window(widget)
            for enabled in (True, False):
                set_click_through(widget, enabled)
                exstyle = self._exstyle(hwnd)
                self.assertFalse(exstyle & 0x00080000, "WS_EX_LAYERED must stay clear")
                self.assertFalse(exstyle & 0x00000020, "WS_EX_TRANSPARENT must stay clear")
        finally:
            widget.close()

    def test_hit_test_transparent_only_when_click_through(self):
        overlay = FrozenOverlay()
        try:
            rect = QRect(100, 100, 300, 200)
            overlay.configure(rect, click_through=True)
            img = QImage(300, 200, QImage.Format.Format_ARGB32)
            img.fill(0xFF336699)
            overlay.show_frame(img)
            _app.processEvents()
            hwnd = self._require_real_window(overlay)
            center = wintypes.POINT(rect.center().x(), rect.center().y())
            top = ctypes.windll.user32.WindowFromPoint(center)
            if not top:
                self.skipTest("WindowFromPoint unavailable (offscreen platform?)")
            # Click-through ON: hit test must skip the overlay.
            self.assertNotEqual(int(top), hwnd)
            # Click-through OFF: overlay receives the hit.
            overlay.configure(rect, click_through=False)
            _app.processEvents()
            top = ctypes.windll.user32.WindowFromPoint(center)
            self.assertEqual(int(top), hwnd)
        finally:
            overlay.hide_overlay()
            overlay.close()


if __name__ == "__main__":
    unittest.main()
