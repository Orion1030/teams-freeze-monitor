from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional, Callable
from ctypes import windll, c_int, c_void_p, c_uint, byref, POINTER, Structure, c_uint32

import numpy as np
from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtGui import QImage

try:
    import winrt.windows.graphics.capture as wgc
    import winrt.windows.graphics.capture.interop as wgc_interop
    import winsdk.windows.graphics.directx.direct3d11 as d3d11
    import winsdk.windows.graphics.directx as dx
    import winsdk.windows.foundation as foundation
    import winsdk.windows.system as system
    import winsdk.windows.graphics as graphics

    _WGC_IMPORT_AVAILABLE = True
except ImportError:  # winsdk/winrt optional; the mss path is the supported fallback
    wgc = wgc_interop = d3d11 = dx = foundation = system = graphics = None  # type: ignore[assignment]
    _WGC_IMPORT_AVAILABLE = False

# D3D11 via ctypes for texture copy
ID3D11Device = c_void_p
ID3D11DeviceContext = c_void_p
ID3D11Texture2D = c_void_p
IDXGIResource = c_void_p

DXGI_FORMAT_B8G8R8A8_UNORM = 87
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000

class D3D11_TEXTURE2D_DESC(Structure):
    _fields_ = [
        ("Width", c_uint),
        ("Height", c_uint),
        ("MipLevels", c_int),
        ("ArraySize", c_int),
        ("Format", c_int),
        ("SampleDesc", c_uint * 2),  # DXGI_SAMPLE_DESC
        ("Usage", c_int),
        ("BindFlags", c_uint),
        ("CPUAccessFlags", c_uint),
        ("MiscFlags", c_uint),
    ]

class D3D11_MAPPED_SUBRESOURCE(Structure):
    _fields_ = [
        ("pData", c_void_p),
        ("RowPitch", c_uint),
        ("DepthPitch", c_uint),
    ]

LOG = logging.getLogger(__name__)


@dataclass
class CapturedFrame:
    """A captured frame with metadata."""
    image: QImage
    timestamp: float
    capture_duration_ms: float
    frame_number: int


class WGCCapture:
    """
    Windows Graphics Capture implementation for capturing a specific window.
    Uses the Windows.Graphics.Capture API via winsdk.
    """
    
    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self._session: Optional[wgc.GraphicsCaptureSession] = None
        self._frame_pool: Optional[wgc.Direct3D11CaptureFramePool] = None
        self._item: Optional[wgc.GraphicsCaptureItem] = None
        self._device: Optional[d3d11.IDirect3DDevice] = None
        self._d3d_device: Optional[c_void_p] = None
        self._d3d_context: Optional[c_void_p] = None
        self._staging_texture: Optional[c_void_p] = None
        self._width = 0
        self._height = 0
        self._frame_callback: Optional[Callable[[np.ndarray], None]] = None
        self._running = False
        self._frame_count = 0
        self._last_frame_time = 0.0
        
    def initialize(self) -> bool:
        """Initialize WGC capture for the target window using HWND."""
        if not _WGC_IMPORT_AVAILABLE:
            LOG.info("WGC unavailable (winsdk/winrt not installed), using mss fallback")
            return False
        if not hasattr(d3d11.IDirect3DDevice, "CreateFromD3D11Device"):
            # Known winsdk limitation: no D3D11 device factory is exposed, so
            # frame-surface readback cannot be implemented via winsdk. Fall
            # back honestly instead of silently dropping every frame.
            LOG.info("WGC unavailable (winsdk missing CreateFromD3D11Device factory), using mss fallback")
            return False
        try:
            # Create WindowId from HWND and use try_create_from_window_id
            import winsdk.windows.ui as ui
            wid = ui.WindowId(self.hwnd)
            self._item = wgc.GraphicsCaptureItem.try_create_from_window_id(wid)
            
            if self._item is None:
                LOG.error(f"Failed to create capture item for HWND {self.hwnd}")
                return False
            
            LOG.info(f"Created capture item: {self._item.display_name}")
            
            # Create D3D11 device - winsdk doesn't expose CreateFromD3D11Device factory
            # This is a known limitation of the python winsdk package
            self._device = d3d11.IDirect3DDevice.CreateFromD3D11Device(None)  # Will use default
            
            # Create frame pool
            self._frame_pool = wgc.Direct3D11CaptureFramePool.CreateFreeThreaded(
                self._device,
                dx.DirectXPixelFormat.B8G8R8A8UIntNormalized,
                2,  # Number of frames
                self._item.Size
            )
            
            # Create session
            self._session = self._frame_pool.CreateCaptureSession(self._item)
            
            # Subscribe to frame arrived event
            self._frame_pool.FrameArrived += self._on_frame_arrived
            
            self._width = int(self._item.Size.Width)
            self._height = int(self._item.Size.Height)
            
            LOG.info(f"WGC initialized: {self._width}x{self._height}")
            return True
            
        except AttributeError as e:
            if "CreateFromD3D11Device" in str(e):
                LOG.info("WGC unavailable (winsdk missing CreateFromD3D11Device factory), using mss fallback")
                return False
            LOG.exception("WGC initialization failed")
            return False
        except Exception as e:
            LOG.exception("WGC initialization failed")
            return False

    def start(self, frame_callback: Callable[[np.ndarray], None]) -> bool:
        """Start capturing frames."""
        if not self._running and self._frame_pool:
            self._frame_callback = frame_callback
            self._running = True
            self._session.StartCapture()
            return True
        return False

    def stop(self) -> None:
        """Stop capturing."""
        self._running = False
        if self._session:
            self._session.Close()
        if self._frame_pool:
            self._frame_pool.Close()

    def _on_frame_arrived(self, sender, args) -> None:
        """Handle new frame arrival."""
        if not self._running or not self._frame_callback:
            return
            
        frame = sender.TryGetNextFrame()
        if frame is None:
            return
            
        try:
            # Get the frame surface
            surface = frame.Surface
            if surface is None:
                return
                
            # Copy to staging texture and read back
            # This requires D3D11 device context operations
            # For now, log and return
            self._frame_count += 1
            self._last_frame_time = time.time()
            
        except Exception as e:
            LOG.exception("Frame processing failed")
        finally:
            frame.Close()


class WGCCaptureFallback:
    """
    Fallback capture using mss when WGC is not available.
    Maintains the same interface for compatibility.
    Supports both full monitor and window-specific capture.
    """
    
    def __init__(self, hwnd: Optional[int] = None, monitor_index: int = 1, fps: int = 30):
        import mss
        self.hwnd = hwnd
        self.monitor_index = monitor_index
        self.fps = max(1, int(fps))
        # mss.MSS is the current API; mss.mss() is deprecated.
        self._sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        self._running = False
        self._frame_callback: Optional[Callable[[np.ndarray], None]] = None
        self._capture_thread: Optional[threading.Thread] = None
        self._frame_count = 0
        self._last_frame_time = 0.0
        
        # Get capture region
        self._monitor = self._get_capture_region()
        self._width = self._monitor["width"]
        self._height = self._monitor["height"]
    
    def _get_capture_region(self) -> dict:
        """Get the capture region - either window rect or full monitor."""
        if self.hwnd is not None:
            # Try to get window rect
            try:
                from ctypes import windll, wintypes
                rect = wintypes.RECT()
                if windll.user32.GetWindowRect(self.hwnd, byref(rect)):
                    width = rect.right - rect.left
                    height = rect.bottom - rect.top
                    if width > 0 and height > 0:
                        return {
                            "left": rect.left,
                            "top": rect.top,
                            "width": width,
                            "height": height
                        }
            except Exception:
                pass
        
        # Fallback to monitor
        monitors = self._sct.monitors
        if self.monitor_index < len(monitors):
            return monitors[self.monitor_index]
        return monitors[1] if len(monitors) > 1 else monitors[0]

    def initialize(self) -> bool:
        return True

    def start(self, frame_callback: Callable[[np.ndarray], None]) -> bool:
        if self._running:
            return False
        self._frame_callback = frame_callback
        self._running = True
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._capture_thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        if self._capture_thread:
            self._capture_thread.join(timeout=2.0)

    def _capture_loop(self) -> None:
        import time
        while self._running:
            start = time.perf_counter()
            try:
                # Refresh capture region in case window moved
                if self.hwnd is not None:
                    self._monitor = self._get_capture_region()
                    self._width = self._monitor["width"]
                    self._height = self._monitor["height"]
                
                raw = self._sct.grab(self._monitor)
                # Convert to numpy array (BGRA)
                img = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(
                    self._height, self._width, 4
                )
                self._frame_count += 1
                self._last_frame_time = time.time()
                if self._frame_callback:
                    self._frame_callback(img.copy())
            except Exception as e:
                LOG.exception("Capture loop error")
            
            # Throttle to configured fps
            elapsed = time.perf_counter() - start
            sleep_time = max(0, 1 / self.fps - elapsed)
            if sleep_time > 0:
                time.sleep(sleep_time)


def create_capture(hwnd: Optional[int] = None, monitor_index: int = 1, fps: int = 30):
    """
    Factory function to create the best available capture method.
    Tries WGC first, falls back to mss.
    """
    if hwnd is not None:
        capture = WGCCapture(hwnd)
        if capture.initialize():
            LOG.info("Using WGC capture")
            return capture
        LOG.info("WGC not available, falling back to mss")

    # Fallback to monitor/window capture
    capture = WGCCaptureFallback(hwnd, monitor_index, fps)
    LOG.info("Using mss capture fallback")
    return capture


class LatestFrameMailbox:
    """
    Size-1 overwrite mailbox decoupling capture from analysis.

    Ownership contract: the producer transfers ownership of a newly
    created numpy array on put() and must NEVER mutate a published
    frame. The consumer treats published frames as read-only.
    If a capture source reuses an underlying buffer, it must copy
    before publishing.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: Optional[tuple[np.ndarray, float, int]] = None

    def put(self, frame: np.ndarray, timestamp: float, seq: int) -> None:
        with self._lock:
            self._latest = (frame, timestamp, seq)

    def peek(self) -> Optional[tuple[np.ndarray, float, int]]:
        with self._lock:
            return self._latest

    def clear(self) -> None:
        with self._lock:
            self._latest = None


def _physical_window_rect(hwnd: Optional[int]) -> dict | None:
    """Live outer window rect in physical pixels, or None if unavailable."""
    if hwnd is None:
        return None
    try:
        from ctypes import wintypes

        rect = wintypes.RECT()
        if windll.user32.GetWindowRect(int(hwnd), byref(rect)):
            return {
                "left": int(rect.left),
                "top": int(rect.top),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
            }
    except Exception:
        LOG.debug("GetWindowRect failed for target window", exc_info=True)
    return None


class CaptureManager(QObject):
    """
    Capture-only component. Grabs Teams window frames on a capture
    thread and publishes owned copies into a size-1 mailbox.
    FreezeMonitor polls the mailbox at its own (independent) rate.
    """

    capture_started = Signal()
    capture_stopped = Signal()
    capture_error = Signal(str)

    def __init__(self, hwnd: Optional[int] = None, monitor_index: int = 1, fps: int = 30):
        super().__init__()
        self.mailbox = LatestFrameMailbox()
        self._hwnd = hwnd
        self._capture = create_capture(hwnd, monitor_index, fps)
        self._seq = 0
        self._seq_lock = threading.Lock()
        self._running = False

    def reset_sequence(self) -> None:
        """Restart the published sequence (thread-safe; called on start/configure)."""
        with self._seq_lock:
            self._seq = 0

    def start(self) -> bool:
        if self._running:
            return True

        def callback(frame: np.ndarray) -> None:
            # frame is a newly owned copy from the capture source
            # (mss path copies in WGCCaptureFallback); publish only.
            # Sequence assignment and publication are atomic so seq is
            # monotonic in the mailbox even across a concurrent reset.
            with self._seq_lock:
                self._seq += 1
                self.mailbox.put(frame, time.time(), self._seq)

        if self._capture.start(callback):
            self._running = True
            self.capture_started.emit()
            return True
        self.capture_error.emit("Failed to start capture")
        return False

    def stop(self) -> None:
        if self._running:
            self._running = False
            self._capture.stop()
            self.capture_stopped.emit()

    def get_stats(self) -> dict:
        stats = {
            "frame_count": getattr(self._capture, "_frame_count", 0),
            "last_frame_time": getattr(self._capture, "_last_frame_time", 0.0),
            "width": getattr(self._capture, "_width", 0),
            "height": getattr(self._capture, "_height", 0),
        }
        # Window/monitor position in physical screen coordinates. When a
        # window is targeted, the live outer window rect is authoritative
        # for every backend (the WGC path has no _monitor dict).
        window_rect = _physical_window_rect(self._hwnd) if self._hwnd is not None else None
        if window_rect is not None:
            stats.update(window_rect)
        elif hasattr(self._capture, "_monitor") and isinstance(self._capture._monitor, dict):
            stats["left"] = self._capture._monitor.get("left", 0)
            stats["top"] = self._capture._monitor.get("top", 0)
        else:
            stats["left"] = 0
            stats["top"] = 0
        return stats

    def get_window_rect(self):
        """Current capture rectangle (outer Teams window) in physical pixels."""
        from PySide6.QtCore import QRect
        s = self.get_stats()
        return QRect(int(s["left"]), int(s["top"]), int(s["width"]), int(s["height"]))
