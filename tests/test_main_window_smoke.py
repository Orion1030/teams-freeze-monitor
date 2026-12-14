import unittest

from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.settings_dialog import SettingsDialog

_app = QApplication.instance() or QApplication([])


class MainWindowSmokeTests(unittest.TestCase):
    def test_main_window_constructs_and_closes(self):
        window = MainWindow()
        self.assertEqual(window.monitor.status.value, "ACTIVE")
        self.assertEqual(window.freeze_threshold_label.text(), f"{window.config.freeze_threshold:.2f}")
        self.assertEqual(window.recovery_threshold_label.text(), f"{window.config.recovery_threshold:.2f}")
        # Status indicator is shown at startup with the play (start) affordance.
        self.assertTrue(window.status_overlay.isVisible())
        self.assertFalse(window.status_overlay._monitoring)
        window.close()

    def test_settings_dialog_constructs(self):
        window = MainWindow()
        try:
            dialog = SettingsDialog(window.config, window)
            self.assertEqual(dialog.capture_fps.value(), window.config.capture_fps)
            self.assertEqual(dialog.buffer_limit.value(), window.config.buffer_limit)
            dialog.close()
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
