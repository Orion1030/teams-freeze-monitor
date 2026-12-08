from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

LOG = logging.getLogger(__name__)

DEFAULT_LOG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", ""),
    "Packages",
    "MSTeams_8wekyb3d8bbwe",
    "LocalCache",
    "Microsoft",
    "MSTeams",
    "Logs",
)

DEFAULT_LOG_PATTERNS = [
    "reconnect",
    "connection lost",
    "connection interrupted",
    "media transport",
    "transport error",
    "ice.*fail",
    "network.*error",
    "disconnected",
]


class TeamsLogMonitor(QObject):
    pattern_matched = Signal(str)
    log_message = Signal(str)

    def __init__(self, log_dir: str = "", patterns: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.log_dir = log_dir or DEFAULT_LOG_DIR
        self.patterns = [p for p in (patterns or DEFAULT_LOG_PATTERNS) if p.strip()]
        self._compiled = [re.compile(p, re.IGNORECASE) for p in self.patterns]
        self._current_file: Path | None = None
        self._position = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._running = False

    def set_patterns(self, patterns: list[str]) -> None:
        self.patterns = [p for p in patterns if p.strip()]
        self._compiled = [re.compile(p, re.IGNORECASE) for p in self.patterns]

    def start(self) -> None:
        self._running = True
        self._timer.start(500)

    def stop(self) -> None:
        self._running = False
        self._timer.stop()

    def _newest_log_file(self) -> Path | None:
        base = Path(self.log_dir)
        if not base.exists():
            return None
        candidates = list(base.rglob("MSTeams_*.log"))
        if not candidates:
            return None
        return max(candidates, key=lambda p: p.stat().st_mtime)

    def _poll(self) -> None:
        if not self._running:
            return
        newest = self._newest_log_file()
        if newest is None:
            return
        if newest != self._current_file:
            self._current_file = newest
            try:
                self._position = newest.stat().st_size
            except OSError:
                self._position = 0
            self.log_message.emit(f"Teams log monitor: tailing {newest.name}")
            return
        try:
            size = newest.stat().st_size
        except OSError:
            return
        if size < self._position:
            self._position = 0
        if size == self._position:
            return
        try:
            with newest.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self._position)
                chunk = fh.read()
                self._position = fh.tell()
        except OSError:
            return
        for line in chunk.splitlines():
            for regex in self._compiled:
                if regex.search(line):
                    LOG.info("Teams log pattern matched: %s", regex.pattern)
                    self.pattern_matched.emit(regex.pattern)
                    break