import types
import unittest

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.overlays.frozen_overlay import FrozenOverlay
from app.overlays.status_overlay import StatusOverlay
from app.utils.windows import process_dpi_awareness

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


if __name__ == "__main__":
    unittest.main()
