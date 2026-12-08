from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.core.pattern_matcher import MatchResult
from app.models.connection_state import ConnectionState


@dataclass
class StateTransition:
    previous: ConnectionState
    current: ConnectionState
    reason: str
    show_overlay: bool = False
    hide_overlay: bool = False
    pattern: str | None = None


class ConnectionStateMachine:
    def __init__(self, recovery_confirmation_count: int = 2) -> None:
        self.recovery_confirmation_count = max(1, recovery_confirmation_count)
        self.state = ConnectionState.CONNECTED
        self.healthy_count = 0
        self.total_disconnections = 0
        self.last_recovery_time: datetime | None = None

    def set_paused(self, paused: bool) -> StateTransition:
        previous = self.state
        if paused:
            self.state = ConnectionState.PAUSED
            self.healthy_count = 0
            return StateTransition(previous, self.state, "Monitoring paused", hide_overlay=True)
        self.state = ConnectionState.CONNECTED
        self.healthy_count = 0
        return StateTransition(previous, self.state, "Monitoring resumed", hide_overlay=True)

    def set_error(self, message: str) -> StateTransition:
        previous = self.state
        self.state = ConnectionState.ERROR
        self.healthy_count = 0
        return StateTransition(previous, self.state, message)

    def reset(self) -> StateTransition:
        previous = self.state
        self.state = ConnectionState.CONNECTED
        self.healthy_count = 0
        return StateTransition(previous, self.state, "Monitoring reset", hide_overlay=True)

    def process_detection(
        self,
        disconnection_match: MatchResult | None,
        ocr_success: bool,
        timestamp: datetime | None = None,
    ) -> StateTransition | None:
        if self.state in (ConnectionState.PAUSED, ConnectionState.ERROR):
            return None

        timestamp = timestamp or datetime.now()

        if not ocr_success:
            self.healthy_count = 0
            return None

        if disconnection_match is not None:
            self.healthy_count = 0
            pattern_text = disconnection_match.pattern.text
            if self.state == ConnectionState.CONNECTED:
                previous = self.state
                self.state = ConnectionState.DISCONNECTED
                self.total_disconnections += 1
                return StateTransition(
                    previous,
                    self.state,
                    f"Disconnection detected: {pattern_text}",
                    show_overlay=True,
                    pattern=pattern_text,
                )
            if self.state == ConnectionState.RECOVERING:
                previous = self.state
                self.state = ConnectionState.DISCONNECTED
                return StateTransition(
                    previous,
                    self.state,
                    f"Disconnection reappeared: {pattern_text}",
                    pattern=pattern_text,
                )
            return None

        if self.state == ConnectionState.DISCONNECTED:
            previous = self.state
            self.state = ConnectionState.RECOVERING
            self.healthy_count = 1
            if self.healthy_count >= self.recovery_confirmation_count:
                self.state = ConnectionState.CONNECTED
                self.last_recovery_time = timestamp
                self.healthy_count = 0
                return StateTransition(previous, self.state, "Recovery confirmed", hide_overlay=True)
            return StateTransition(previous, self.state, "Potential recovery detected")

        if self.state == ConnectionState.RECOVERING:
            self.healthy_count += 1
            if self.healthy_count >= self.recovery_confirmation_count:
                previous = self.state
                self.state = ConnectionState.CONNECTED
                self.last_recovery_time = timestamp
                self.healthy_count = 0
                return StateTransition(previous, self.state, "Recovery confirmed", hide_overlay=True)
        return None

