import unittest

from app.core.pattern_matcher import MatchResult
from app.core.state_manager import ConnectionStateMachine
from app.models.app_config import DetectionPattern
from app.models.connection_state import ConnectionState


def disconnect_match(text="Reconnecting"):
    pattern = DetectionPattern(text)
    return MatchResult("disconnect", pattern, text)


class StateManagerTests(unittest.TestCase):
    def test_disconnection_is_immediate(self):
        machine = ConnectionStateMachine(recovery_confirmation_count=2)
        transition = machine.process_detection(disconnect_match(), True)
        self.assertEqual(machine.state, ConnectionState.DISCONNECTED)
        self.assertTrue(transition.show_overlay)

    def test_recovery_requires_two_healthy_checks(self):
        machine = ConnectionStateMachine(recovery_confirmation_count=2)
        machine.process_detection(disconnect_match(), True)
        transition = machine.process_detection(None, True)
        self.assertEqual(machine.state, ConnectionState.RECOVERING)
        self.assertFalse(transition.hide_overlay)
        transition = machine.process_detection(None, True)
        self.assertEqual(machine.state, ConnectionState.CONNECTED)
        self.assertTrue(transition.hide_overlay)

    def test_disconnection_reappearing_resets_recovery(self):
        machine = ConnectionStateMachine(recovery_confirmation_count=3)
        machine.process_detection(disconnect_match(), True)
        machine.process_detection(None, True)
        self.assertEqual(machine.state, ConnectionState.RECOVERING)
        machine.process_detection(disconnect_match(), True)
        self.assertEqual(machine.state, ConnectionState.DISCONNECTED)
        self.assertEqual(machine.healthy_count, 0)

    def test_ocr_failure_is_not_recovery(self):
        machine = ConnectionStateMachine(recovery_confirmation_count=2)
        machine.process_detection(disconnect_match(), True)
        machine.process_detection(None, False)
        self.assertEqual(machine.state, ConnectionState.DISCONNECTED)

    def test_repeated_disconnection_events_are_counted(self):
        machine = ConnectionStateMachine(recovery_confirmation_count=1)
        machine.process_detection(disconnect_match(), True)
        machine.process_detection(None, True)
        machine.process_detection(disconnect_match("Connection lost"), True)
        self.assertEqual(machine.total_disconnections, 2)


if __name__ == "__main__":
    unittest.main()

