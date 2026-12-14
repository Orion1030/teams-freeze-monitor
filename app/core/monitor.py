from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, QRect, Signal, Slot, QTimer
from PySide6.QtGui import QImage

from app.core.mad_analyzer import MADAnalyzer
from app.core.wgc_capture import CaptureManager
from app.overlays.frozen_overlay import FrozenOverlay

LOG = logging.getLogger(__name__)


class MonitorStatus(Enum):
    """Freeze detection states owned by FreezeMonitor."""
    ACTIVE = "ACTIVE"          # Video is live
    UNCERTAIN = "UNCERTAIN"    # One low-motion frame observed
    FROZEN = "FROZEN"          # Two consecutive low-motion frames
    RECOVERING = "RECOVERING"  # One high-motion frame observed while frozen


@dataclass(frozen=True)
class BufferedFrame:
    """One valid analyzed Teams frame retained in the ring buffer."""
    timestamp: float
    frame: QImage                       # owned copy, window-sized
    score: float | None                 # MAD vs previous valid frame; None = baseline frame
    eligible_for_last_valid: bool       # processed in steady ACTIVE (before==ACTIVE and after==ACTIVE)


@dataclass
class MonitorSnapshot:
    status: MonitorStatus
    score: float | None
    timestamp: float
    overlay_visible: bool
    has_last_valid: bool
    buffered_frames: int


@dataclass
class MonitorConfig:
    """Expected latency at defaults: ~500-750 ms (two observations at 250 ms + alignment).

    Dual-threshold hysteresis:
      score < freeze_threshold    -> low/stagnant (ACTIVE -> UNCERTAIN -> FROZEN)
      score >= recovery_threshold -> certain motion (FROZEN -> RECOVERING -> ACTIVE)
      between                     -> neutral, hold current status
    """
    target_hwnd: Optional[int] = None
    monitor_index: int = 1
    capture_fps: int = 30
    analysis_interval_ms: int = 250
    freeze_threshold: float = 1.0
    recovery_threshold: float = 5.0
    buffer_limit: int = 20
    click_through: bool = True
    diagnostic_border: bool = False


class _MotionZone(Enum):
    LOW = "LOW"          # score < freeze_threshold: stagnant
    NEUTRAL = "NEUTRAL"  # between thresholds: hold current status
    HIGH = "HIGH"        # score >= recovery_threshold: certain motion


class FreezeMonitor(QObject):
    """
    Sole owner of freeze detection decisions (Architecture v5.1).

    CaptureManager publishes owned Teams frames into a size-1 mailbox;
    this monitor polls the mailbox on an independent analysis timer,
    validates frames with MADAnalyzer, classifies low/high motion,
    buffers valid frames, promotes a lagged LastValidFrame, and drives
    the window-aligned FrozenOverlay.
    """

    state_changed = Signal(object)            # MonitorSnapshot
    overlay_visibility_changed = Signal(bool)
    log_message = Signal(str)

    def __init__(self, config: Optional[MonitorConfig] = None, parent=None):
        super().__init__(parent)
        self._config = config or MonitorConfig()
        self._config.recovery_threshold = max(
            float(self._config.recovery_threshold), float(self._config.freeze_threshold))
        self._analyzer = MADAnalyzer()
        self._capture: Optional[CaptureManager] = None
        self._overlay: Optional[FrozenOverlay] = None

        self._status = MonitorStatus.ACTIVE
        self._buffer: deque[BufferedFrame] = deque(maxlen=max(4, self._config.buffer_limit))
        self._last_valid_frame: Optional[QImage] = None
        self._overlay_visible = False
        self._last_score: Optional[float] = None
        self._last_processed_seq = -1

        self._running = False
        self._paused = False

        self._analysis_timer = QTimer(self)
        self._analysis_timer.setInterval(max(50, int(self._config.analysis_interval_ms)))
        self._analysis_timer.timeout.connect(self._analysis_tick)

    # -- read-only views (UI/tests) -------------------------------------
    @property
    def status(self) -> MonitorStatus:
        return self._status

    @property
    def config(self) -> MonitorConfig:
        return self._config

    @property
    def last_valid_frame(self) -> Optional[QImage]:
        return self._last_valid_frame

    @property
    def overlay_visible(self) -> bool:
        return self._overlay_visible

    def get_snapshot(self) -> MonitorSnapshot:
        return MonitorSnapshot(
            status=self._status,
            score=self._last_score,
            timestamp=0.0,
            overlay_visible=self._overlay_visible,
            has_last_valid=self._last_valid_frame is not None,
            buffered_frames=len(self._buffer),
        )

    # -- lifecycle --------------------------------------------------------
    def configure(self, config: MonitorConfig) -> None:
        was_running = self._running
        self._stop_internal()
        self._config = config
        self._config.recovery_threshold = max(
            float(self._config.recovery_threshold), float(self._config.freeze_threshold))
        self._analysis_timer.setInterval(max(50, int(config.analysis_interval_ms)))
        self._recreate_capture()
        self._reset_state()
        if was_running:
            self.start()

    def start(self) -> bool:
        if self._running:
            return True
        self._ensure_capture()
        self._reset_state()
        assert self._capture is not None
        if not self._capture.start():
            self.log_message.emit("Failed to start capture")
            return False
        self._running = True
        self._paused = False
        self._analysis_timer.start()
        LOG.info("FreezeMonitor started (capture_fps=%s, analysis_interval_ms=%s, freeze_t=%s, recovery_t=%s)",
                 self._config.capture_fps, self._config.analysis_interval_ms,
                 self._config.freeze_threshold, self._config.recovery_threshold)
        self._emit_snapshot()
        return True

    def stop(self) -> None:
        self._stop_internal()
        self._running = False
        self._paused = False

    def pause(self, paused: bool) -> None:
        if paused:
            self._paused = True
            self._analysis_timer.stop()
            # Next valid frame after resume re-establishes the MAD baseline
            # (score=None) instead of comparing across the pause gap.
            self._analyzer.reset_baseline()
        else:
            self._paused = False
            if self._running:
                self._analysis_timer.start()

    def _stop_internal(self) -> None:
        self._analysis_timer.stop()
        if self._capture is not None:
            self._capture.stop()
        self._hide_overlay()

    def _ensure_capture(self) -> None:
        if self._capture is None:
            self._recreate_capture()

    def _recreate_capture(self) -> None:
        if self._capture is not None:
            self._capture.stop()
        self._capture = CaptureManager(
            hwnd=self._config.target_hwnd,
            monitor_index=self._config.monitor_index,
            fps=self._config.capture_fps,
            analysis_interval_ms=self._config.analysis_interval_ms,
        )
        # Clean-grab coordination: capture thread asks (queued) for the
        # overlay to be hidden around periodic overlay-free grabs.
        self._capture.overlay_hide_requested.connect(self._hide_overlay_for_clean_grab)
        self._capture.overlay_show_requested.connect(self._show_overlay_after_clean_grab)

    def _reset_state(self) -> None:
        if self._capture is not None:
            self._capture.mailbox.clear()
            # Capture restarts its sequence; stale frames/seq must not leak.
            self._capture.reset_sequence()
            self._capture.set_overlay_visible(False)
        self._last_processed_seq = -1
        self._status = MonitorStatus.ACTIVE
        self._buffer = deque(maxlen=max(4, self._config.buffer_limit))
        self._last_valid_frame = None
        self._last_score = None
        self._analyzer.reset_baseline()
        self._hide_overlay()

    # -- per-tick processing ---------------------------------------------
    @Slot()
    def _analysis_tick(self) -> None:
        if self._paused or self._capture is None:
            return
        # While the overlay is visible, consume only clean (overlay-free)
        # frames; a contaminated latest frame must never drive detection.
        if self._overlay_visible:
            item = self._capture.mailbox.peek_clean()
        else:
            item = self._capture.mailbox.peek()
        if item is None:
            return
        frame_arr, timestamp, seq = item
        if seq <= self._last_processed_seq:
            return
        self._last_processed_seq = seq

        try:
            result = self._analyzer.analyze(frame_arr)
        except Exception:
            LOG.exception("MAD analysis failed")
            return

        if not result.roi_valid:
            # Invalid frames never copy, never append, never change state.
            return

        qimage = self._array_to_qimage(frame_arr)
        if qimage is None:
            return

        status_before = self._status

        if result.score is None:
            # Baseline frame (first valid / post-resume): append, no transition.
            eligible = status_before == MonitorStatus.ACTIVE
            self._buffer.append(BufferedFrame(timestamp, qimage, None, eligible))
            self._last_score = None
            self._sync_overlay()
            self._emit_snapshot()
            return

        score = float(result.score)
        zone = self._classify(score)
        next_status = self._next_status(status_before, zone)
        eligible = (status_before == MonitorStatus.ACTIVE
                    and next_status == MonitorStatus.ACTIVE)

        self._buffer.append(BufferedFrame(timestamp, qimage, score, eligible))

        # Lag promotion: only on certain motion resulting in ACTIVE, and only
        # from an eligible candidate (steady-ACTIVE frame).
        if zone == _MotionZone.HIGH and next_status == MonitorStatus.ACTIVE and len(self._buffer) >= 2:
            candidate = self._buffer[-2]
            if candidate.eligible_for_last_valid:
                self._last_valid_frame = candidate.frame

        self._status = next_status
        self._last_score = score
        if next_status != status_before:
            LOG.info("FreezeMonitor %s -> %s (score=%.3f, zone=%s, freeze_t=%s, recovery_t=%s)",
                     status_before.value, next_status.value, score, zone.value,
                     self._config.freeze_threshold, self._config.recovery_threshold)
            self.log_message.emit(
                f"{status_before.value} -> {next_status.value} (MAD={score:.2f})"
            )

        self._sync_overlay()
        self._emit_snapshot()

    def _classify(self, score: float) -> "_MotionZone":
        if score < self._config.freeze_threshold:
            return _MotionZone.LOW
        if score >= self._config.recovery_threshold:
            return _MotionZone.HIGH
        return _MotionZone.NEUTRAL

    @staticmethod
    def _next_status(current: MonitorStatus, zone: "_MotionZone") -> MonitorStatus:
        if zone == _MotionZone.NEUTRAL:
            return current
        if zone == _MotionZone.LOW:
            return {
                MonitorStatus.ACTIVE: MonitorStatus.UNCERTAIN,
                MonitorStatus.UNCERTAIN: MonitorStatus.FROZEN,
                MonitorStatus.FROZEN: MonitorStatus.FROZEN,
                MonitorStatus.RECOVERING: MonitorStatus.FROZEN,
            }[current]
        return {
            MonitorStatus.ACTIVE: MonitorStatus.ACTIVE,
            MonitorStatus.UNCERTAIN: MonitorStatus.ACTIVE,
            MonitorStatus.FROZEN: MonitorStatus.RECOVERING,
            MonitorStatus.RECOVERING: MonitorStatus.ACTIVE,
        }[current]

    # -- overlay -----------------------------------------------------------
    def _sync_overlay(self) -> None:
        if (self._status == MonitorStatus.FROZEN
                and self._last_valid_frame is not None
                and not self._overlay_visible):
            self._ensure_overlay()
            assert self._overlay is not None
            self._overlay.configure(self._get_capture_rect(), self._config.click_through)
            self._overlay.diagnostic_border = bool(self._config.diagnostic_border)
            self._overlay.show_frame(self._last_valid_frame)
            self._overlay_visible = True
            if self._capture is not None:
                self._capture.set_overlay_visible(True)
            self.overlay_visibility_changed.emit(True)
            LOG.info("Frozen overlay shown (last valid Teams frame)")
        elif self._status == MonitorStatus.ACTIVE and self._overlay_visible:
            self._hide_overlay()

        if self._overlay_visible and self._overlay is not None:
            rect = self._get_capture_rect()
            if rect != self._overlay.physical_rect:
                self._overlay.update_geometry(rect)

    def _ensure_overlay(self) -> None:
        if self._overlay is None:
            self._overlay = FrozenOverlay()

    def _hide_overlay(self) -> None:
        if self._overlay is not None:
            self._overlay.hide_overlay()
        if self._overlay_visible:
            self._overlay_visible = False
            if self._capture is not None:
                self._capture.set_overlay_visible(False)
                # Drop any contaminated latest frame captured while shown.
                self._capture.mailbox.clear()
            self.overlay_visibility_changed.emit(False)

    @Slot()
    def _hide_overlay_for_clean_grab(self) -> None:
        """GUI thread: hide the overlay so the capture thread's grab cannot
        contain it, then release the waiting capture thread."""
        if self._overlay is not None:
            self._overlay.hide_overlay()
        if self._capture is not None:
            self._capture.notify_overlay_hidden()

    @Slot()
    def _show_overlay_after_clean_grab(self) -> None:
        """GUI thread: re-show the frozen frame after a clean grab."""
        if (self._overlay_visible and self._overlay is not None
                and self._last_valid_frame is not None):
            self._overlay.show_frame(self._last_valid_frame)

    def _get_capture_rect(self) -> QRect:
        if self._capture is not None:
            return self._capture.get_window_rect()
        return QRect(0, 0, 1920, 1080)

    def _emit_snapshot(self) -> None:
        snap = self.get_snapshot()
        snap.timestamp = self._buffer[-1].timestamp if self._buffer else 0.0
        self.state_changed.emit(snap)

    # -- frame conversion ---------------------------------------------------
    @staticmethod
    def _array_to_qimage(arr: np.ndarray) -> Optional[QImage]:
        """Owned deep copy of a capture frame. Format matches channel order."""
        if arr is None or arr.size == 0:
            return None
        contig = np.ascontiguousarray(arr)  # keep alive until copy() completes
        if contig.ndim == 3 and contig.shape[2] == 4:      # BGRA
            h, w = contig.shape[:2]
            # DXGI/mss alpha is undefined on some drivers (can be 0). The
            # desktop is opaque, so force alpha=255 on our OWN copy (never
            # mutating the published mailbox frame): a 0-alpha pixmap drawn
            # with SourceOver would paint (nearly) nothing.
            owned = contig.copy()
            try:
                LOG.debug("BGRA alpha sampled mean=%.2f", float(owned[::16, ::16, 3].mean()))
            except Exception:
                pass
            owned[:, :, 3] = 255
            img = QImage(owned.data, w, h, owned.strides[0],
                         QImage.Format.Format_ARGB32)
            return img.copy()
        if contig.ndim == 3 and contig.shape[2] == 3:      # BGR
            h, w = contig.shape[:2]
            img = QImage(contig.data, w, h, contig.strides[0],
                         QImage.Format.Format_BGR888)
            return img.copy()
        if contig.ndim == 2:                               # grayscale
            h, w = contig.shape
            img = QImage(contig.data, w, h, contig.strides[0],
                         QImage.Format.Format_Grayscale8)
            return img.copy()
        return None
