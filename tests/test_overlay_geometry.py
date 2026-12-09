import unittest

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from app.overlays.frozen_overlay import _convert_relative, _select_screen

_app = QApplication.instance() or QApplication([])


class FakeScreen:
    def __init__(self, name, geometry, dpr):
        self._name = name
        self._geometry = geometry
        self._dpr = dpr

    def name(self):
        return self._name

    def geometry(self):
        return self._geometry

    def devicePixelRatio(self):
        return self._dpr


class OverlayGeometryTests(unittest.TestCase):
    def setUp(self):
        # Mirrors a real dual-monitor setup: primary Qt name is a model
        # string that never matches the Win32 device name.
        self.primary = FakeScreen("DELL SE2722H", QRect(0, 0, 1920, 1080), 1.0)
        self.secondary = FakeScreen(r"\\.\DISPLAY1", QRect(1920, 0, 1920, 1080), 1.0)
        self.screens = [self.primary, self.secondary]

    def test_select_screen_by_device_name(self):
        # Regression: name() must be called; bound-method comparison never matched.
        chosen = _select_screen(self.screens, QRect(1920, 0, 1920, 1080), r"\\.\DISPLAY1")
        self.assertIs(chosen, self.secondary)

    def test_select_screen_by_origin_when_names_differ(self):
        # Regression: equal-size fallback used to always pick the first screen.
        chosen = _select_screen(self.screens, QRect(0, 0, 1920, 1080), r"\\.\DISPLAY5")
        self.assertIs(chosen, self.primary)
        chosen2 = _select_screen(self.screens, QRect(1920, 0, 1920, 1080), r"\\.\DISPLAY9")
        self.assertIs(chosen2, self.secondary)

    def test_convert_relative_second_display(self):
        logical = _convert_relative(
            QRect(2600, 100, 800, 600), self.secondary, QRect(1920, 0, 1920, 1080), 1.0
        )
        self.assertEqual(logical, QRect(2600, 100, 800, 600))

    def test_convert_relative_negative_origin_display(self):
        left_screen = FakeScreen("LEFT", QRect(-1920, 0, 1920, 1080), 1.0)
        logical = _convert_relative(
            QRect(-1000, 50, 800, 600), left_screen, QRect(-1920, 0, 1920, 1080), 1.0
        )
        self.assertEqual(logical, QRect(-1000, 50, 800, 600))

    def test_convert_relative_with_dpi_scaling(self):
        scaled = FakeScreen("SCALED", QRect(1920, 0, 1280, 720), 1.5)
        # Physical monitor 2880x1620 at dpr 1.5; window at physical offset 300,150.
        logical = _convert_relative(
            QRect(2880 + 300, 150, 1500, 900), scaled, QRect(2880, 0, 2880, 1620), 1.5
        )
        self.assertEqual(logical, QRect(1920 + 200, 100, 1000, 600))


if __name__ == "__main__":
    unittest.main()
