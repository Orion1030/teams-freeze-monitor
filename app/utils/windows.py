from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter


LOG = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_F12 = 0x7B


def is_windows() -> bool:
    return os.name == "nt"


def process_dpi_awareness() -> str:
    """Human-readable process DPI awareness (diagnostics for overlay placement).

    Returns one of DPI_UNAWARE / SYSTEM / PER_MONITOR / PER_MONITOR_V2-ish
    descriptions, or an 'unavailable' marker off-Windows/on failure. The
    physical→logical overlay math assumes PER_MONITOR(_V2); SYSTEM/UNAWARE
    processes get virtualized coordinates and can misplace overlays on
    scaled laptop displays.
    """
    if not is_windows():
        return "n/a (not Windows)"
    try:
        shcore = ctypes.windll.shcore
        kernel32 = ctypes.windll.kernel32
        shcore.GetProcessDpiAwareness.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        shcore.GetProcessDpiAwareness.restype = ctypes.c_long
        awareness = ctypes.c_int(-1)
        hr = shcore.GetProcessDpiAwareness(kernel32.GetCurrentProcess(), ctypes.byref(awareness))
        if hr != 0:
            return f"unknown (GetProcessDpiAwareness hr=0x{hr & 0xFFFFFFFF:08x})"
        return {
            0: "DPI_UNAWARE",
            1: "SYSTEM",
            2: "PER_MONITOR",
        }.get(int(awareness.value), f"value={awareness.value}")
    except Exception:
        LOG.debug("GetProcessDpiAwareness failed", exc_info=True)
        return "unavailable"


def window_handle(widget) -> int:
    return int(widget.winId())


def set_click_through(widget, enabled: bool) -> bool:
    if not is_windows():
        return False
    hwnd = window_handle(widget)
    user32 = ctypes.windll.user32
    current = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enabled:
        updated = current | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
    else:
        updated = current & ~WS_EX_TRANSPARENT
    return bool(user32.SetWindowLongW(hwnd, GWL_EXSTYLE, updated))


def exclude_from_capture(widget) -> bool:
    """Exclude the window from capture via WDA_EXCLUDEFROMCAPTURE.

    Returns True only when full capture exclusion was applied. The legacy
    WDA_MONITOR fallback is reported as failure (with a warning) so callers
    do not mistake partial protection for exclusion — screen-rectangle
    capture (mss) may still see the window in that case.
    """
    if not is_windows():
        return False
    hwnd = window_handle(widget)
    user32 = ctypes.windll.user32
    user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    try:
        if user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            return True
        if user32.SetWindowDisplayAffinity(hwnd, WDA_MONITOR):
            LOG.warning(
                "WDA_EXCLUDEFROMCAPTURE unavailable; WDA_MONITOR fallback applied "
                "(capture exclusion may be partial)"
            )
        return False
    except Exception:
        LOG.exception("SetWindowDisplayAffinity failed")
        return False


def focus_window(widget) -> bool:
    if not is_windows():
        return False
    hwnd = window_handle(widget)
    user32 = ctypes.windll.user32
    try:
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        LOG.exception("SetForegroundWindow failed")
        return False


def current_memory_mb() -> float | None:
    if not is_windows():
        return None
    process = ctypes.windll.kernel32.GetCurrentProcess()

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = PROCESS_MEMORY_COUNTERS_EX()
    counters.cb = ctypes.sizeof(counters)
    ok = ctypes.windll.psapi.GetProcessMemoryInfo(
        process, ctypes.byref(counters), counters.cb
    )
    if not ok:
        return None
    return counters.WorkingSetSize / (1024 * 1024)


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback: Callable[[], None], hotkey_id: int = 9912) -> None:
        super().__init__()
        self.callback = callback
        self.hotkey_id = hotkey_id
        self.registered = False

    def register(self) -> bool:
        if not is_windows():
            return False
        self.registered = bool(
            ctypes.windll.user32.RegisterHotKey(
                None, self.hotkey_id, MOD_CONTROL | MOD_SHIFT, VK_F12
            )
        )
        return self.registered

    def unregister(self) -> None:
        if self.registered and is_windows():
            ctypes.windll.user32.UnregisterHotKey(None, self.hotkey_id)
        self.registered = False

    def nativeEventFilter(self, event_type, message):
        if is_windows():
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                self.callback()
                return True, 0
        return False, 0


def get_window_title(hwnd: int) -> str | None:
    """Get window title from HWND."""
    if not is_windows():
        return None
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length == 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def is_window_visible(hwnd: int) -> bool:
    """Check if window is visible."""
    if not is_windows():
        return False
    return bool(ctypes.windll.user32.IsWindowVisible(hwnd))


def is_window_minimized(hwnd: int) -> bool:
    """Check if window is minimized."""
    if not is_windows():
        return False
    return bool(ctypes.windll.user32.IsIconic(hwnd))

