from __future__ import annotations

from typing import TypeVar

from app.models.connection_state import ConnectionState


T = TypeVar("T")


class ScreenshotManager:
    def __init__(self) -> None:
        self.previous_valid_screenshot: T | None = None
        self.last_valid_screenshot: T | None = None
        self.frozen_screenshot: T | None = None

    def update_from_capture(self, screenshot: T, state: ConnectionState) -> None:
        if state == ConnectionState.CONNECTED:
            if self.last_valid_screenshot is not None:
                self.previous_valid_screenshot = self._copy(self.last_valid_screenshot)
            self.last_valid_screenshot = self._copy(screenshot)

    def freeze(self, prefer_previous: bool = True) -> T | None:
        source = None
        if prefer_previous and self.previous_valid_screenshot is not None:
            source = self.previous_valid_screenshot
        elif self.last_valid_screenshot is not None:
            source = self.last_valid_screenshot

        if source is None:
            return None
        self.frozen_screenshot = self._copy(source)
        return self.frozen_screenshot

    def clear_freeze(self) -> None:
        self.frozen_screenshot = None

    @staticmethod
    def _copy(value: T) -> T:
        copy_method = getattr(value, "copy", None)
        if callable(copy_method):
            return copy_method()
        return value

