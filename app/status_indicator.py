from __future__ import annotations

from PySide6.QtGui import QColor

from app.models.connection_state import ConnectionState


STATE_COLORS = {
    ConnectionState.CONNECTED: QColor("#22c55e"),
    ConnectionState.DISCONNECTED: QColor("#ef4444"),
    ConnectionState.RECOVERING: QColor("#eab308"),
    ConnectionState.PAUSED: QColor("#9ca3af"),
    ConnectionState.ERROR: QColor("#f97316"),
}


def color_for_state(state: ConnectionState | str) -> QColor:
    if isinstance(state, str):
        try:
            state = ConnectionState(state)
        except ValueError:
            state = ConnectionState.ERROR
    return STATE_COLORS.get(state, STATE_COLORS[ConnectionState.ERROR])

