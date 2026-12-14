import time
import unittest

import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

from app.core.mad_analyzer import MADAnalyzer
from app.core.wgc_capture import CaptureManager, LatestFrameMailbox, _physical_window_rect

_app = QApplication.instance() or QApplication([])


def noise_frame(h: int, w: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)


class MADResizeTests(unittest.TestCase):
    def test_small_frame_downsamples_without_crash(self):
        analyzer = MADAnalyzer()
        small = noise_frame(40, 60, seed=1)
        self.assertEqual(analyzer._preprocess(small).shape, (MADAnalyzer.TARGET_H, MADAnalyzer.TARGET_W))
        r1 = analyzer.analyze(small)
        self.assertTrue(r1.roi_valid)
        self.assertIsNone(r1.score)
        r2 = analyzer.analyze(small.copy())
        self.assertEqual(r2.score, 0.0)

    def test_tiny_frame_preprocess_exact_size(self):
        analyzer = MADAnalyzer()
        tiny = noise_frame(8, 8, seed=2)
        self.assertEqual(analyzer._preprocess(tiny).shape, (MADAnalyzer.TARGET_H, MADAnalyzer.TARGET_W))
        analyzer.analyze(tiny)  # must not raise

    def test_empty_frame_is_invalid(self):
        analyzer = MADAnalyzer()
        result = analyzer.analyze(np.zeros((0, 0, 4), dtype=np.uint8))
        self.assertFalse(result.roi_valid)
        self.assertIsNone(result.score)


class MailboxCleanSlotTests(unittest.TestCase):
    def test_clean_slot_survives_dirty_overwrites(self):
        mailbox = LatestFrameMailbox()
        mailbox.put(noise_frame(4, 4, 1), 1.0, 1, clean=False)
        self.assertIsNone(mailbox.peek_clean())
        self.assertEqual(mailbox.peek()[2], 1)

        mailbox.put(noise_frame(4, 4, 2), 2.0, 2, clean=True)
        self.assertEqual(mailbox.peek_clean()[2], 2)

        mailbox.put(noise_frame(4, 4, 3), 3.0, 3, clean=False)
        self.assertEqual(mailbox.peek()[2], 3)
        self.assertEqual(mailbox.peek_clean()[2], 2)

        mailbox.clear()
        self.assertIsNone(mailbox.peek())
        self.assertIsNone(mailbox.peek_clean())


class CaptureManagerStatsTests(unittest.TestCase):
    def test_get_stats_reports_live_window_rect(self):
        widget = QWidget()
        widget.resize(320, 200)
        widget.move(40, 30)
        hwnd = int(widget.winId())
        expected = _physical_window_rect(hwnd)
        if expected is None:
            self.skipTest("GetWindowRect unavailable for test window (offscreen?)")
        manager = CaptureManager(hwnd=hwnd, monitor_index=1, fps=5)
        try:
            stats = manager.get_stats()
            for key in ("left", "top", "width", "height"):
                self.assertEqual(stats[key], expected[key], key)
            self.assertEqual(manager.get_window_rect().width(), expected["width"])
        finally:
            manager.stop()
            widget.close()

    def test_clean_grab_cadence(self):
        manager = CaptureManager(monitor_index=1, fps=8, analysis_interval_ms=250)
        try:
            self.assertEqual(manager._clean_every, 2)
            # Overlay hidden: every grab is clean.
            self.assertTrue(manager._should_clean_grab())
            # Overlay visible: one clean grab per analysis interval (2 grabs).
            manager.set_overlay_visible(True)
            self.assertFalse(manager._should_clean_grab())
            self.assertTrue(manager._should_clean_grab())
            self.assertFalse(manager._should_clean_grab())
            manager.set_overlay_visible(False)
            self.assertTrue(manager._should_clean_grab())
        finally:
            manager.stop()

    def test_sequence_starts_and_resets(self):
        manager = CaptureManager(monitor_index=1, fps=30)
        try:
            self.assertTrue(manager.start())
            deadline = time.time() + 2.0
            while time.time() < deadline and manager.mailbox.peek() is None:
                time.sleep(0.02)
            item = manager.mailbox.peek()
            self.assertIsNotNone(item, "capture thread published no frame")
            self.assertGreaterEqual(item[2], 1)
            manager.stop()
            manager.reset_sequence()
            self.assertEqual(manager._seq, 0)
        finally:
            manager.stop()


if __name__ == "__main__":
    unittest.main()
