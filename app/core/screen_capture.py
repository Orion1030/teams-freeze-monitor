from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

import mss
from PySide6.QtGui import QImage

from app.utils.monitor_utils import MonitorInfo, monitor_by_index


class CaptureError(RuntimeError):
    pass


@dataclass
class CapturedFrame:
    image: QImage
    monitor: MonitorInfo
    captured_at: datetime
    duration_ms: float


class ScreenCapture:
    def capture_monitor(self, monitor_index: int) -> CapturedFrame:
        start = time.perf_counter()
        monitor = monitor_by_index(monitor_index)
        try:
            with mss.mss() as sct:
                raw = sct.grab(
                    {
                        "left": monitor.left,
                        "top": monitor.top,
                        "width": monitor.width,
                        "height": monitor.height,
                    }
                )
                image = QImage(
                    raw.bgra,
                    raw.width,
                    raw.height,
                    raw.width * 4,
                    QImage.Format.Format_ARGB32,
                ).copy()
        except Exception as exc:
            raise CaptureError(f"Failed to capture monitor {monitor_index}: {exc}") from exc

        duration_ms = (time.perf_counter() - start) * 1000
        return CapturedFrame(
            image=image,
            monitor=monitor,
            captured_at=datetime.now(),
            duration_ms=duration_ms,
        )


def crop_ocr_region(image: QImage, region: dict[str, int] | None) -> QImage:
    if not region:
        return image.copy()
    x = max(0, int(region.get("x", 0)))
    y = max(0, int(region.get("y", 0)))
    width = max(1, int(region.get("width", image.width() - x)))
    height = max(1, int(region.get("height", image.height() - y)))
    width = min(width, image.width() - x)
    height = min(height, image.height() - y)
    return image.copy(x, y, width, height)

