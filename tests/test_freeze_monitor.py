import unittest

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from app.core.mad_analyzer import MADAnalyzer
from app.core.monitor import FreezeMonitor, MonitorConfig, MonitorStatus

_app = QApplication.instance() or QApplication([])


def make_frame(seed: int) -> np.ndarray:
    """Random-noise BGRA frame: ROI-valid, distinct seeds have high MAD."""
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(180, 320, 4), dtype=np.uint8)


def blank_frame() -> np.ndarray:
    return np.zeros((180, 320, 4), dtype=np.uint8)


def offset_frame(base: np.ndarray, delta: int = 3) -> np.ndarray:
    """Frame with small uniform change: MAD ~3, i.e. neutral between
    freeze_threshold=1.0 and recovery_threshold=5.0."""
    return np.clip(base.astype(np.int32) + delta, 0, 255).astype(np.uint8)


class FreezeMonitorTests(unittest.TestCase):
    def setUp(self):
        self.rect = QRect(0, 0, 320, 180)
        config = MonitorConfig(
            capture_fps=30,
            analysis_interval_ms=250,
            freeze_threshold=1.0,
            recovery_threshold=5.0,
            buffer_limit=20,
            click_through=True,
        )
        self.monitor = FreezeMonitor(config)
        self.monitor.configure(config)  # creates capture + mailbox, resets state
        self.monitor._get_capture_rect = lambda: QRect(self.rect)
        self._seq = 0

    def tearDown(self):
        self.monitor.stop()
        if self.monitor._overlay is not None:
            self.monitor._overlay.close()

    def feed(self, arr: np.ndarray, seq: int | None = None) -> None:
        if seq is None:
            self._seq += 1
            seq = self._seq
        self.monitor._capture.mailbox.put(arr.copy(), float(seq), seq)
        self.monitor._analysis_tick()

    def feed_highs(self, *seeds: int) -> list:
        for s in seeds:
            self.feed(make_frame(s))
        return [e.frame for e in self.monitor._buffer]

    def make_frozen(self):
        """A,B,C,D live highs then D repeated twice -> FROZEN with overlay showing C."""
        refs = self.feed_highs(1, 2, 3, 4)
        d = make_frame(4)
        self.feed(d)
        self.feed(d)
        assert self.monitor.status == MonitorStatus.FROZEN
        return refs

    # -- baseline / lag promotion ----------------------------------------
    def test_first_valid_frame_is_baseline_only(self):
        self.feed(make_frame(1))
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.assertEqual(len(self.monitor._buffer), 1)
        self.assertIsNone(self.monitor._buffer[0].score)
        self.assertIsNone(self.monitor.last_valid_frame)
        self.assertFalse(self.monitor.overlay_visible)

    def test_lag_promotion_on_high_frames(self):
        refs = self.feed_highs(1, 2)
        self.assertIs(self.monitor.last_valid_frame, refs[0])  # A promoted after B
        self.feed(make_frame(3))
        self.assertIs(self.monitor.last_valid_frame, refs[1])  # B promoted after C

    # -- freeze -----------------------------------------------------------
    def test_one_low_is_uncertain_no_overlay(self):
        self.feed_highs(1, 2, 3, 4)
        self.feed(make_frame(4))  # identical to previous -> low
        self.assertEqual(self.monitor.status, MonitorStatus.UNCERTAIN)
        self.assertFalse(self.monitor.overlay_visible)

    def test_two_lows_freeze_and_show_lag_valid_frame(self):
        refs = self.make_frozen()
        self.assertTrue(self.monitor.overlay_visible)
        # Lag rule: frame before the potentially-frozen run (C), not D.
        self.assertIs(self.monitor.last_valid_frame, refs[2])
        self.assertEqual(self.monitor._overlay.physical_rect, QRect(0, 0, 320, 180))

    def test_not_joined_static_start_freezes_without_overlay(self):
        a = make_frame(1)
        for _ in range(4):
            self.feed(a)
        self.assertEqual(self.monitor.status, MonitorStatus.FROZEN)
        self.assertIsNone(self.monitor.last_valid_frame)
        self.assertFalse(self.monitor.overlay_visible)
        self.assertIsNone(self.monitor._overlay)

    def test_uncertain_false_alarm_returns_active_without_overlay(self):
        self.feed_highs(1, 2)
        self.feed(make_frame(2))   # low -> UNCERTAIN
        self.assertEqual(self.monitor.status, MonitorStatus.UNCERTAIN)
        self.feed(make_frame(3))   # high -> ACTIVE
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.assertFalse(self.monitor.overlay_visible)
        self.assertIsNone(self.monitor._overlay)

    # -- recovery ----------------------------------------------------------
    def test_recovery_two_highs_hides_overlay_and_strict_eligibility(self):
        self.make_frozen()
        self.feed(make_frame(5))  # high -> RECOVERING
        self.assertEqual(self.monitor.status, MonitorStatus.RECOVERING)
        self.assertTrue(self.monitor.overlay_visible)

        self.feed(make_frame(6))  # high -> ACTIVE, overlay hides
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.assertFalse(self.monitor.overlay_visible)

        # Strict eligibility: recovery-transition frames are not promotable.
        last_before = self.monitor.last_valid_frame
        self.feed(make_frame(7))  # ACTIVE high; candidate (frame 6) ineligible
        self.assertIs(self.monitor.last_valid_frame, last_before)
        g_ref = self.monitor._buffer[-1].frame
        self.feed(make_frame(8))  # ACTIVE high; candidate (frame 7) eligible
        self.assertIs(self.monitor.last_valid_frame, g_ref)

    def test_aborted_recovery_returns_to_frozen_overlay_stays(self):
        self.make_frozen()
        e = make_frame(5)
        self.feed(e)  # high -> RECOVERING
        self.assertEqual(self.monitor.status, MonitorStatus.RECOVERING)
        self.feed(e)  # identical -> low -> FROZEN
        self.assertEqual(self.monitor.status, MonitorStatus.FROZEN)
        self.assertTrue(self.monitor.overlay_visible)

    # -- neutral zone (dual-threshold hysteresis) --------------------------
    def test_neutral_score_holds_active_and_uncertain(self):
        self.feed_highs(1, 2)
        b = make_frame(2)
        self.feed(offset_frame(b))  # MAD ~3: neutral
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.feed(b)  # identical to last analyzed? no: vs offset frame MAD ~3 neutral... use b again -> still neutral
        self.feed(b)  # identical to previous b -> score 0 -> low -> UNCERTAIN
        self.assertEqual(self.monitor.status, MonitorStatus.UNCERTAIN)
        self.feed(offset_frame(b))  # neutral: hold UNCERTAIN (not FROZEN, not ACTIVE)
        self.assertEqual(self.monitor.status, MonitorStatus.UNCERTAIN)

    def test_neutral_score_holds_frozen_and_recovering(self):
        self.make_frozen()
        d = make_frame(4)
        self.feed(offset_frame(d))  # neutral vs d: hold FROZEN, overlay stays
        self.assertEqual(self.monitor.status, MonitorStatus.FROZEN)
        self.assertTrue(self.monitor.overlay_visible)
        e = make_frame(5)
        self.feed(e)  # high -> RECOVERING
        self.assertEqual(self.monitor.status, MonitorStatus.RECOVERING)
        self.feed(offset_frame(e))  # neutral: hold RECOVERING
        self.assertEqual(self.monitor.status, MonitorStatus.RECOVERING)
        self.assertTrue(self.monitor.overlay_visible)
        self.feed(make_frame(6))  # high -> ACTIVE, overlay hides
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.assertFalse(self.monitor.overlay_visible)

    # -- invalid / duplicate / pause --------------------------------------
    def test_invalid_frame_ignored_and_baseline_not_advanced(self):
        refs = self.feed_highs(1, 2)
        self.feed(blank_frame())
        self.assertEqual(len(self.monitor._buffer), 2)
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.feed(make_frame(3))  # compared against frame 2 (last valid), not blank
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.assertIs(self.monitor.last_valid_frame, refs[1])

    def test_duplicate_sequence_dropped(self):
        a = make_frame(1)
        self.feed(a, seq=10)
        self.feed(a, seq=10)  # duplicate
        self.assertEqual(len(self.monitor._buffer), 1)

    def test_pause_resets_baseline(self):
        self.feed_highs(1, 2, 3)
        self.monitor.pause(True)
        self.feed(make_frame(4))
        self.assertEqual(len(self.monitor._buffer), 3)  # paused: nothing processed
        self.monitor.pause(False)
        self.feed(make_frame(4))  # baseline re-established
        self.assertIsNone(self.monitor._buffer[-1].score)
        self.assertEqual(self.monitor.status, MonitorStatus.ACTIVE)
        self.feed(make_frame(4))  # identical -> low -> UNCERTAIN (not FROZEN)
        self.assertEqual(self.monitor.status, MonitorStatus.UNCERTAIN)

    # -- buffer / geometry --------------------------------------------------
    def test_buffer_limit_evicts_oldest(self):
        config = MonitorConfig(buffer_limit=4, freeze_threshold=1.0, recovery_threshold=5.0)
        monitor = FreezeMonitor(config)
        monitor.configure(config)
        try:
            for s in range(1, 8):
                self._seq += 1
                monitor._capture.mailbox.put(make_frame(s), float(self._seq), self._seq)
                monitor._analysis_tick()
            self.assertEqual(len(monitor._buffer), 4)
        finally:
            monitor.stop()

    def test_overlay_geometry_syncs_when_window_moves(self):
        self.make_frozen()
        self.assertEqual(self.monitor._overlay.physical_rect, QRect(0, 0, 320, 180))
        self.rect = QRect(50, 60, 320, 180)
        self.feed(make_frame(4))  # still low/frozen; valid tick syncs geometry
        self.assertEqual(self.monitor._overlay.physical_rect, QRect(50, 60, 320, 180))


    def test_overlay_visible_uses_only_clean_frames(self):
        self.make_frozen()
        self.assertTrue(self.monitor.overlay_visible)
        # Dirty (overlay-contaminated) HIGH frame: ignored while visible.
        self._seq += 1
        self.monitor._capture.mailbox.put(make_frame(9), float(self._seq), self._seq, clean=False)
        self.monitor._analysis_tick()
        self.assertEqual(self.monitor.status, MonitorStatus.FROZEN)
        # Clean HIGH frame: drives RECOVERING.
        self._seq += 1
        self.monitor._capture.mailbox.put(make_frame(10), float(self._seq), self._seq, clean=True)
        self.monitor._analysis_tick()
        self.assertEqual(self.monitor.status, MonitorStatus.RECOVERING)


class MADAnalyzerTests(unittest.TestCase):
    def test_identical_zero_changed_positive(self):
        analyzer = MADAnalyzer()
        a = make_frame(1)
        r1 = analyzer.analyze(a)
        self.assertIsNone(r1.score)
        self.assertTrue(r1.roi_valid)
        r2 = analyzer.analyze(a.copy())
        self.assertEqual(r2.score, 0.0)
        r3 = analyzer.analyze(make_frame(2))
        self.assertGreater(r3.score, 2.0)

    def test_invalid_blank_does_not_advance_baseline(self):
        analyzer = MADAnalyzer()
        a = make_frame(1)
        analyzer.analyze(a)
        rb = analyzer.analyze(blank_frame())
        self.assertFalse(rb.roi_valid)
        self.assertIsNone(rb.score)
        r2 = analyzer.analyze(a.copy())
        self.assertEqual(r2.score, 0.0)  # still compared against A

    def test_reset_baseline(self):
        analyzer = MADAnalyzer()
        analyzer.analyze(make_frame(1))
        analyzer.analyze(make_frame(2))
        analyzer.reset_baseline()
        r = analyzer.analyze(make_frame(2))
        self.assertIsNone(r.score)
        self.assertTrue(r.roi_valid)

    def test_input_not_mutated(self):
        analyzer = MADAnalyzer()
        a = make_frame(1)
        before = a.copy()
        analyzer.analyze(a)
        analyzer.analyze(make_frame(2))
        self.assertTrue(np.array_equal(a, before))


if __name__ == "__main__":
    unittest.main()
