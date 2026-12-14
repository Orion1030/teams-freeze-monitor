from __future__ import annotations

from dataclasses import dataclass

import mss


@dataclass(frozen=True)
class MonitorInfo:
    index: int
    left: int
    top: int
    width: int
    height: int
    is_virtual: bool = False

    @property
    def label(self) -> str:
        prefix = "Virtual desktop" if self.is_virtual else f"Monitor {self.index}"
        return f"{prefix}: {self.width}x{self.height} at ({self.left}, {self.top})"

    @property
    def geometry_tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.width, self.height)


def enumerate_monitors() -> list[MonitorInfo]:
    sct_factory = getattr(mss, "MSS", None) or getattr(mss, "mss")
    with sct_factory() as sct:
        monitors = []
        for index, mon in enumerate(sct.monitors):
            monitors.append(
                MonitorInfo(
                    index=index,
                    left=int(mon["left"]),
                    top=int(mon["top"]),
                    width=int(mon["width"]),
                    height=int(mon["height"]),
                    is_virtual=index == 0,
                )
            )
        return monitors


def monitor_by_index(index: int) -> MonitorInfo:
    monitors = enumerate_monitors()
    for monitor in monitors:
        if monitor.index == index:
            return monitor
    for monitor in monitors:
        if not monitor.is_virtual:
            return monitor
    return monitors[0]

