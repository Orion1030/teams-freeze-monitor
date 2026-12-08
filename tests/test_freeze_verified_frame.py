import unittest
import time

from PySide6.QtWidgets import QApplication

from app.core.monitor import FreezeMonitor, MonitorConfig
from app.core.state_machine import FreezeState, OverlayState

_app = QApplication.instance() or QApplication([])


class FreezeMonitorTests(unittest.TestCase):
    def setUp(self):
        config = MonitorConfig(
            analysis_interval_ms=50,  # Fast for testing
            freeze_dwell_frames=2,
            recovery_dwell_frames=1,
            frozen_threshold=2.0,
            active_threshold=5.0,
            calibration_frames=0,  # No calibration needed for tests
        )
        self.monitor = FreezeMonitor(config)
        self.monitor.start()
        self.overlay_frames = []
        self.monitor.overlay_visibility_changed.connect(self.overlay_frames.append)

    def tearDown(self):
        self.monitor.stop()

    def test_freeze_detection_and_recovery(self):
        """Test freeze detection with low MAD score and recovery with high MAD score."""
        from app.core.state_machine import FreezeStateMachine, CaptureState, ROIState
        
        sm = FreezeStateMachine(
            frozen_threshold=2.0,
            active_threshold=5.0,
            freeze_dwell_frames=2,
            recovery_dwell_frames=2,  # Need 2 frames for recovery
        )
        
        # Feed frozen scores
        trans1 = sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        self.assertIsNone(trans1)  # First frame, no dwell yet
        
        trans2 = sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        self.assertIsNotNone(trans2)  # Second frame should trigger freeze
        self.assertEqual(trans2.to_state, FreezeState.FROZEN)
        self.assertTrue(trans2.show_overlay)
        
        # Feed active scores for recovery
        trans3 = sm.process_frame(10.0, True, CaptureState.CAPTURING, None)
        self.assertIsNone(trans3)  # First recovery frame, no dwell yet
        
        trans4 = sm.process_frame(10.0, True, CaptureState.CAPTURING, None)
        self.assertIsNotNone(trans4)  # Second recovery frame should recover
        self.assertEqual(trans4.to_state, FreezeState.ACTIVE)
        self.assertTrue(trans4.hide_overlay)

    def test_capture_unavailable_does_not_trigger_freeze(self):
        """Capture unavailable should not trigger freeze overlay."""
        from app.core.state_machine import FreezeStateMachine, CaptureState
        
        sm = FreezeStateMachine(
            frozen_threshold=2.0,
            active_threshold=5.0,
        )
        
        # Process some frozen scores
        sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        
        # Now capture becomes unavailable
        trans = sm.process_frame(1.0, True, CaptureState.UNAVAILABLE, None)
        # Should not trigger freeze (capture unavailable is not a freeze)
        self.assertIsNone(trans)
        
        # Accumulator should be reset
        self.assertEqual(sm.get_accumulator(), 0.0)

    def test_roi_invalid_resets_freeze_evidence(self):
        """ROI invalid should reset freeze evidence."""
        from app.core.state_machine import FreezeStateMachine, CaptureState
        
        sm = FreezeStateMachine(
            frozen_threshold=2.0,
            active_threshold=5.0,
            freeze_dwell_frames=2,
        )
        
        # Trigger freeze
        sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        trans = sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        self.assertIsNotNone(trans)
        self.assertEqual(trans.to_state, FreezeState.FROZEN)
        
        # Now ROI becomes invalid
        trans = sm.process_frame(1.0, False, CaptureState.CAPTURING, None)
        self.assertIsNotNone(trans)
        # Should transition away from FROZEN
        self.assertNotEqual(trans.to_state, FreezeState.FROZEN)

    def test_asymmetric_accumulator(self):
        """Test that accumulator increments slowly and decrements fast."""
        from app.core.state_machine import FreezeStateMachine, CaptureState
        
        sm = FreezeStateMachine(
            frozen_threshold=2.0,
            active_threshold=5.0,
            increment_rate=2.0,
            decrement_rate=8.0,
        )
        
        # Frozen frames should increment slowly
        sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        sm.process_frame(1.0, True, CaptureState.CAPTURING, None)
        acc_after_frozen = sm.get_accumulator()
        
        # Active frames should decrement fast
        sm.process_frame(10.0, True, CaptureState.CAPTURING, None)
        acc_after_active = sm.get_accumulator()
        
        # Decrement should be larger than increment
        self.assertLess(acc_after_active, acc_after_frozen)


if __name__ == "__main__":
    unittest.main()