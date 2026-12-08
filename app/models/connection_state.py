from __future__ import annotations

from enum import Enum


class ConnectionState(str, Enum):
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    RECOVERING = "RECOVERING"
    PAUSED = "PAUSED"
    ERROR = "ERROR"

