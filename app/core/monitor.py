from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal, Slot, QRect
from PySide6.QtGui import QImage

from app.core.calibration import CalibrationManager, CalibrationConfig
from app.core.mad_analyzer import MADAnalyzer, MADResult
from app.core.state_machine import (
    CaptureState, FreezeState, OverlayState, ROIState,
    FreezeStateMachine, StateSnapshot, Transition
)
from app.core.wgc_capture import CaptureManager
from app.overlays.frozen_overlay import FrozenOverlay, OverlayController
from app.ui.window_selector import WindowSelectorWidget

LOG = logging.getLogger(__name__)


@dataclass
class MonitorConfig:
    """Configuration for the freeze monitor."""
    # Window selection
    target_hwnd: Optional[int] = None
    monitor_index: int = 1  # Fallback monitor index
    
    # Capture settings
    capture_fps: int = 30
    
    # Analysis settings
    analysis_interval_ms: int = 250  # 4 Hz analysis
    freeze_dwell_frames: int = 8
    recovery_dwell_frames: int = 4
    
    # Accumulator settings
    max_accumulator: float = 100.0
    increment_rate: float = 2.0
    decrement_rate: float = 8.0
    
    # Thresholds (None = calibrated)
    frozen_threshold: Optional[float] = None
    active_threshold: Optional[float] = None
    
    # Cache settings
    cache_expiry_ms: int = 30000
    
    # Calibration
    calibration_frames: int = 60
    conservative_multiplier: float = 2.0
    
    # Overlay
    click_through: bool = True
    stale_indicator: bool = True
    
    # ROI (relative to window/monitor)
    roi_x: float = 0.0
    roi_y: float = 0.0
    roi_width: float = 1.0
    roi_height: float = 1.0


class FreezeMonitor(QObject):
    """
    Main freeze detection monitor integrating all components.
    
    Pipeline:
    1. CaptureManager captures frames from window/monitor
    2. MADAnalyzer computes block MAD scores
    3. CalibrationManager calibrates thresholds
    4. FreezeStateMachine processes scores and manages state
    5. OverlayController displays frozen frame when triggered
    """
    
    # Signals for UI updates
    state_changed = Signal(object)  # StateSnapshot
    frame_captured = Signal(object, float)  # QImage, timestamp
    overlay_visibility_changed = Signal(bool)
    stats_updated = Signal(dict)
    log_message = Signal(str)
    calibration_updated = Signal(object)  # CalibrationStatus
    
    def __init__(self, config: Optional[MonitorConfig] = None, parent=None):
        super().__init__(parent)
        self._config = config or MonitorConfig()
        
        # Components
        self._capture: Optional[CaptureManager] = None
        self._analyzer = MADAnalyzer()
        self._state_machine = FreezeStateMachine(
            frozen_threshold=self._config.frozen_threshold,
            active_threshold=self._config.active_threshold,
            freeze_dwell_frames=self._config.freeze_dwell_frames,
            recovery_dwell_frames=self._config.recovery_dwell_frames,
            max_accumulator=self._config.max_accumulator,
            increment_rate=self._config.increment_rate,
            decrement_rate=self._config.decrement_rate,
            cache_expiry_ms=self._config.cache_expiry_ms,
            calibration_frames=self._config.calibration_frames,
        )
        self._calibration = CalibrationManager(CalibrationConfig(
            min_calibration_frames=self._config.calibration_frames,
            conservative_multiplier=self._config.conservative_multiplier,
        ))
        self._overlay: Optional[OverlayController] = None
        
        # Connections
        self._analyzer.analysis_complete.connect(self._on_analysis_complete)
        self._calibration.calibration_updated.connect(self.calibration_updated.emit)
        self._calibration.calibration_complete.connect(self._on_calibration_complete)
        
        # State
        self._running = False
        self._latest_frame: Optional[QImage] = None
        self._latest_frame_time = 0.0
        self._frame_count = 0
        self._analysis_timer = QTimer()
        self._analysis_timer.timeout.connect(self._run_analysis)
        self._stats_timer = QTimer()
        self._stats_timer.timeout.connect(self._emit_stats)
        self._cache_check_timer = QTimer()
        self._cache_check_timer.timeout.connect(self._check_cache_expiry)
        
        # Stats
        self._stats = {
            "frames_captured": 0,
            "frames_analyzed": 0,
            "freeze_events": 0,
            "recovery_events": 0,
            "avg_mad_score": 0.0,
            "avg_processing_ms": 0.0,
        }
        self._mad_scores = []
        
    def configure(self, config: MonitorConfig) -> None:
        """Update configuration."""
        self._config = config
        self._state_machine = FreezeStateMachine(
            frozen_threshold=config.frozen_threshold,
            active_threshold=config.active_threshold,
            freeze_dwell_frames=config.freeze_dwell_frames,
            recovery_dwell_frames=config.recovery_dwell_frames,
            max_accumulator=config.max_accumulator,
            increment_rate=config.increment_rate,
            decrement_rate=config.decrement_rate,
            cache_expiry_ms=config.cache_expiry_ms,
            calibration_frames=config.calibration_frames,
        )
        self._calibration = CalibrationManager(CalibrationConfig(
            min_calibration_frames=config.calibration_frames,
            conservative_multiplier=config.conservative_multiplier,
        ))
        self._recreate_capture()
        self._recreate_overlay()
        
    def _recreate_capture(self) -> None:
        """Recreate capture manager with new config."""
        if self._capture:
            self._capture.frame_captured.disconnect()
            self._capture.stop()
        
        self._capture = CaptureManager(
            hwnd=self._config.target_hwnd,
            monitor_index=self._config.monitor_index,
        )
        self._capture.frame_captured.connect(self._on_frame_captured)
        self._capture.capture_error.connect(self._on_capture_error)
        
    def _recreate_overlay(self) -> None:
        """Recreate overlay controller."""
        if self._overlay:
            self._overlay.shutdown()
        
        # We need monitor geometry - will be set when capture starts
        self._overlay = None
        
    def start(self) -> bool:
        """Start monitoring."""
        if self._running:
            return True
            
        if not self._capture:
            self._recreate_capture()
            
        if not self._capture.start():
            self.log_message.emit("Failed to start capture")
            return False
            
        self._running = True
        self._analysis_timer.start(self._config.analysis_interval_ms)
        self._stats_timer.start(1000)
        self._cache_check_timer.start(1000)
        
        self.log_message.emit("Monitoring started")
        return True
        
    def stop(self) -> None:
        """Stop monitoring."""
        if not self._running:
            return
            
        self._running = False
        self._analysis_timer.stop()
        self._stats_timer.stop()
        self._cache_check_timer.stop()
        
        if self._capture:
            self._capture.stop()
            
        if self._overlay:
            self._overlay.hide()
            
        self._state_machine.reset()
        self._calibration.reset()
        self._analyzer.reset()
        
        self.log_message.emit("Monitoring stopped")
        
    def pause(self, paused: bool) -> None:
        """Pause/resume monitoring."""
        if paused:
            self._analysis_timer.stop()
            self._cache_check_timer.stop()
        else:
            self._analysis_timer.start(self._config.analysis_interval_ms)
            self._cache_check_timer.start(1000)
    
    @Slot(object, float, int)
    def _on_frame_captured(self, frame_array: np.ndarray, timestamp: float, frame_number: int) -> None:
        """Handle captured frame."""
        self._latest_frame = self._array_to_qimage(frame_array)
        self._latest_frame_time = timestamp
        self._frame_count = frame_number
        self._stats["frames_captured"] += 1
        
        self.frame_captured.emit(self._latest_frame, timestamp)
        
    def _array_to_qimage(self, arr: np.ndarray) -> QImage:
        """Convert numpy array to QImage."""
        if arr.dtype != np.uint8:
            arr = arr.astype(np.uint8)
        
        h, w = arr.shape[:2]
        if arr.shape[2] == 4:  # BGRA
            bytes_per_line = w * 4
            # PySide6 uses Format_ARGB32 for 32-bit ARGB (equivalent to BGRA8888)
            return QImage(arr.data, w, h, bytes_per_line, QImage.Format.Format_ARGB32).copy()
        elif arr.shape[2] == 3:  # BGR
            bytes_per_line = w * 3
            return QImage(arr.data, w, h, bytes_per_line, QImage.Format.Format_BGR888).copy()
        else:
            bytes_per_line = w
            return QImage(arr.data, w, h, bytes_per_line, QImage.Format.Format_Grayscale8).copy()
    
    @Slot(str)
    def _on_capture_error(self, error: str) -> None:
        self.log_message.emit(f"Capture error: {error}")
        
    def _run_analysis(self) -> None:
        """Run MAD analysis on latest frame."""
        if self._latest_frame is None:
            return
            
        # Convert QImage to numpy for analysis
        frame_array = self._qimage_to_array(self._latest_frame)
        if frame_array is None:
            return
            
        self._analyzer.analyze(frame_array)
        
    def _qimage_to_array(self, image: QImage) -> Optional[np.ndarray]:
        """Convert QImage to numpy array."""
        if image.isNull():
            return None
            
        # Convert to format we can work with
        if image.format() != QImage.Format.Format_RGBA8888:
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            
        w = image.width()
        h = image.height()
        ptr = image.bits()
        # PySide6: bits() returns memoryview, use directly with frombuffer
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape(h, w, 4)
        return arr.copy()
    
    @Slot(object)
    def _on_analysis_complete(self, result: MADResult) -> None:
        """Handle MAD analysis result."""
        self._stats["frames_analyzed"] += 1
        self._mad_scores.append(result.score)
        if len(self._mad_scores) > 100:
            self._mad_scores.pop(0)
            
        # Record for calibration
        self._calibration.record_frame(result.score, result.roi_valid)
        
        # If freeze detected during calibration, notify
        if not self._calibration.is_calibrated() and self._state_machine.get_freeze_state() == FreezeState.FROZEN:
            self._calibration.record_freeze_event()
        
        # Process through state machine
        # Determine capture state (simplified - assume capturing if we get frames)
        capture_state = CaptureState.CAPTURING
        
        transition = self._state_machine.process_frame(
            mad_score=result.score,
            roi_valid=result.roi_valid,
            capture_state=capture_state,
            current_frame=self._latest_frame,
            timestamp=datetime.fromtimestamp(result.timestamp),
        )
        
        if transition:
            self._handle_transition(transition)
            
        # Emit state snapshot
        snapshot = self._state_machine.get_snapshot(result.score)
        self.state_changed.emit(snapshot)
        
    def _handle_transition(self, transition: Transition) -> None:
        """Handle state machine transition."""
        if transition.show_overlay and transition.cache_frame:
            self._stats["freeze_events"] += 1
            self.log_message.emit(f"Freeze detected: {transition.reason}")
            
            # Initialize overlay if needed
            if self._overlay is None and self._capture:
                stats = self._capture.get_stats()
                monitor_rect = self._get_monitor_rect(stats)
                self._overlay = OverlayController(monitor_rect, self._config.click_through)
                self._overlay.overlay_visibility_changed.connect(self.overlay_visibility_changed.emit)
                
            if self._overlay and self._latest_frame:
                # Use full frame as frozen (ROI handling would crop here)
                self._overlay.show_frozen_frame(
                    self._latest_frame,
                    self._get_roi_rect(self._latest_frame),
                    self._get_monitor_rect(self._capture.get_stats())
                )
                
        if transition.hide_overlay:
            self._stats["recovery_events"] += 1
            self.log_message.emit(f"Recovery detected: {transition.reason}")
            if self._overlay:
                self._overlay.hide()
                
        if transition.expire_cache:
            if self._overlay:
                self._overlay.set_stale(True)
                
    def _check_cache_expiry(self) -> None:
        """Check for cache expiry."""
        transition = self._state_machine.check_cache_expiry()
        if transition:
            self._handle_transition(transition)
            
    def _get_monitor_rect(self, capture_stats: dict) -> QRect:
        """Get monitor rectangle from capture stats."""
        w = capture_stats.get("width", 1920)
        h = capture_stats.get("height", 1080)
        left = capture_stats.get("left", 0)
        top = capture_stats.get("top", 0)
        return QRect(left, top, w, h)
    
    def _get_roi_rect(self, frame: QImage) -> QRect:
        """Get ROI rectangle from frame."""
        w = frame.width()
        h = frame.height()
        x = int(w * self._config.roi_x)
        y = int(h * self._config.roi_y)
        rw = int(w * self._config.roi_width)
        rh = int(h * self._config.roi_height)
        return QRect(x, y, rw, rh)
    
    def _emit_stats(self) -> None:
        """Emit periodic stats update."""
        avg_mad = sum(self._mad_scores) / len(self._mad_scores) if self._mad_scores else 0
        self._stats["avg_mad_score"] = avg_mad
        
        calib_status = self._calibration.get_status()
        state_snapshot = self._state_machine.get_snapshot(
            self._mad_scores[-1] if self._mad_scores else 0
        )
        
        stats = {
            **self._stats,
            "freeze_state": self._state_machine.get_freeze_state().value,
            "overlay_state": self._state_machine.get_overlay_state().value,
            "accumulator": self._state_machine.get_accumulator(),
            "calibrated": self._calibration.is_calibrated(),
            "calibration_progress": calib_status.progress_percent,
            "frozen_threshold": self._state_machine._frozen_threshold,
            "active_threshold": self._state_machine._active_threshold,
            "cache_age_ms": self._state_machine.get_cached_frame_age_ms(),
            "overlay_visible": self._overlay.is_visible() if self._overlay else False,
        }
        self.stats_updated.emit(stats)
        
    def _on_calibration_complete(self, frozen_thresh: float, active_thresh: float) -> None:
        """Handle calibration completion."""
        self._state_machine.update_thresholds(frozen_thresh, active_thresh)
        self.log_message.emit(
            f"Calibration complete: frozen={frozen_thresh:.2f}, active={active_thresh:.2f}"
        )
        
    def get_stats(self) -> dict:
        return self._stats.copy()
    
    def get_state_snapshot(self) -> StateSnapshot:
        mad = self._mad_scores[-1] if self._mad_scores else 0
        return self._state_machine.get_snapshot(mad)
    
    def _emit_log(self, msg: str) -> None:
        LOG.info(msg)
        self.log_message.emit(msg)


# Import numpy for type hints
import numpy as np