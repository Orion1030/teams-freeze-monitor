import unittest

from app.core.screenshot_manager import ScreenshotManager
from app.models.connection_state import ConnectionState


class DummyImage:
    def __init__(self, value):
        self.value = value

    def copy(self):
        return DummyImage(self.value)


class ScreenshotManagerTests(unittest.TestCase):
    def test_updates_only_while_connected(self):
        manager = ScreenshotManager()
        manager.update_from_capture(DummyImage("clean"), ConnectionState.CONNECTED)
        manager.update_from_capture(DummyImage("bad"), ConnectionState.DISCONNECTED)
        self.assertEqual(manager.last_valid_screenshot.value, "clean")

    def test_freeze_prefers_previous_clean_capture(self):
        manager = ScreenshotManager()
        manager.update_from_capture(DummyImage("clean-1"), ConnectionState.CONNECTED)
        manager.update_from_capture(DummyImage("clean-2"), ConnectionState.CONNECTED)
        frozen = manager.freeze(prefer_previous=True)
        self.assertEqual(frozen.value, "clean-1")
        manager.last_valid_screenshot.value = "mutated"
        self.assertEqual(manager.frozen_screenshot.value, "clean-1")

    def test_clear_freeze(self):
        manager = ScreenshotManager()
        manager.update_from_capture(DummyImage("clean"), ConnectionState.CONNECTED)
        manager.freeze()
        manager.clear_freeze()
        self.assertIsNone(manager.frozen_screenshot)


if __name__ == "__main__":
    unittest.main()

