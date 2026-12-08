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
    if not is_windows():
        return False
    hwnd = window_handle(widget)
    user32 = ctypes.windll.user32
    try:
        if user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            return True
        return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_MONITOR))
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

