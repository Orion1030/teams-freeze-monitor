from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, Signal

LOG = logging.getLogger(__name__)


@dataclass
class CalibrationConfig:
    """Configuration for calibration mode."""
    min_calibration_frames: int = 60        # Frames needed for calibration
    conservative_multiplier: float = 2.0    # Dwell multiplier during calibration
    warning_log_interval: int = 30          # Log warning every N frames when uncalibrated


@dataclass
class CalibrationStatus:
    """Current calibration status."""
    is_calibrated: bool
    frames_collected: int
    frames_needed: int
    progress_percent: float
    frozen_threshold: Optional[float]
    active_threshold: Optional[float]
    mean_score: float
    std_score: float
    in_conservative_mode: bool


class CalibrationManager(QObject):
    """
    Manages calibration of freeze detection thresholds.
    
    During calibration:
    - Collects MAD score statistics
    - Provides conservative monitoring (longer dwell requirements)
    - Warns when operating uncalibrated
    - Transitions to calibrated mode when enough samples collected
    
    If calibration starts during an active freeze:
    - Continues conservative monitoring
    - Logs warning about inconclusive calibration
    - Uses conservative defaults until calibration completes
    """
    
    calibration_updated = Signal(object)  # CalibrationStatus
    calibration_complete = Signal(float, float)  # frozen_thresh, active_thresh
    
    def __init__(self, config: Optional[CalibrationConfig] = None):
        super().__init__()
        self._config = config or CalibrationConfig()
        self._frames_collected = 0
        self._is_calibrated = False
        self._frozen_threshold: Optional[float] = None
        self._active_threshold: Optional[float] = None
        self._mean_score = 0.0
        self._std_score = 0.0
        self._in_conservative_mode = True
        self._freeze_detected_during_calibration = False
        self._warning_counter = 0
        
    def record_frame(self, mad_score: float, roi_valid: bool) -> None:
        """Record a frame for calibration statistics."""
        if not roi_valid:
            return
            
        self._frames_collected += 1
        
        # Running statistics (Welford's algorithm)
        if self._frames_collected == 1:
            self._mean_score = mad_score
            self._std_score = 0.0
        else:
            delta = mad_score - self._mean_score
            self._mean_score += delta / self._frames_collected
            delta2 = mad_score - self._mean_score
            self._std_score = (
                ((self._frames_collected - 1) * self._std_score**2 + delta * delta2) 
                / self._frames_collected
            ) ** 0.5 if self._frames_collected > 1 else 0.0
        
        # Check if calibration complete
        if (not self._is_calibrated and 
            self._frames_collected >= self._config.min_calibration_frames):
            self._finalize_calibration()
        
        # Emit status update
        self._emit_status()
    
    def record_freeze_event(self) -> None:
        """Record that a freeze was detected during calibration."""
        self._freeze_detected_during_calibration = True
        LOG.warning(
            "Freeze detected during calibration — "
            "calibration may be inconclusive. "
            "Using conservative monitoring until calibration completes."
        )
    
    def _finalize_calibration(self) -> None:
        """Finalize calibration and compute thresholds."""
        if self._frames_collected < self._config.min_calibration_frames:
            return
            
        # Compute thresholds
        # Frozen: mean - 1.5*std (but minimum 0.5)
        frozen_thresh = max(0.5, self._mean_score - 1.5 * self._std_score)
        # Active: mean + 1.0*std
        active_thresh = self._mean_score + 1.0 * self._std_score
        
        # Sanity check: frozen must be < active
        if frozen_thresh >= active_thresh:
            frozen_thresh = active_thresh * 0.5
            
        self._frozen_threshold = frozen_thresh
        self._active_threshold = active_thresh
        self._is_calibrated = True
        self._in_conservative_mode = False
        
        if self._freeze_detected_during_calibration:
            LOG.warning(
                f"Calibration completed but freeze was detected during calibration. "
                f"Thresholds: frozen={frozen_thresh:.2f}, active={active_thresh:.2f}. "
                f"Consider recalibrating during normal activity."
            )
        else:
            LOG.info(
                f"Calibration complete: frozen={frozen_thresh:.2f}, "
                f"active={active_thresh:.2f}, mean={self._mean_score:.2f}, "
                f"std={self._std_score:.2f}, frames={self._frames_collected}"
            )
        
        self.calibration_complete.emit(frozen_thresh, active_thresh)
    
    def _emit_status(self) -> None:
        status = CalibrationStatus(
            is_calibrated=self._is_calibrated,
            frames_collected=self._frames_collected,
            frames_needed=self._config.min_calibration_frames,
            progress_percent=min(100.0, 
                self._frames_collected / max(1, self._config.min_calibration_frames) * 100
            ),
            frozen_threshold=self._frozen_threshold,
            active_threshold=self._active_threshold,
            mean_score=self._mean_score,
            std_score=self._std_score,
            in_conservative_mode=self._in_conservative_mode,
        )
        self.calibration_updated.emit(status)
        
        # Log warning periodically if uncalibrated
        if not self._is_calibrated:
            self._warning_counter += 1
            if self._warning_counter % self._config.warning_log_interval == 0:
                LOG.warning(
                    f"Operating uncalibrated: {self._frames_collected}/"
                    f"{self._config.min_calibration_frames} frames. "
                    f"Using conservative defaults. Freeze detection may be delayed."
                )
    
    def get_frozen_threshold(self) -> Optional[float]:
        return self._frozen_threshold
    
    def get_active_threshold(self) -> Optional[float]:
        return self._active_threshold
    
    def is_calibrated(self) -> bool:
        return self._is_calibrated
    
    def get_conservative_multiplier(self) -> float:
        """Get dwell multiplier for conservative mode."""
        return self._config.conservative_multiplier if self._in_conservative_mode else 1.0
    
    def get_status(self) -> CalibrationStatus:
        return CalibrationStatus(
            is_calibrated=self._is_calibrated,
            frames_collected=self._frames_collected,
            frames_needed=self._config.min_calibration_frames,
            progress_percent=min(100.0, self._frames_collected / self._config.min_calibration_frames * 100),
            frozen_threshold=self._frozen_threshold,
            active_threshold=self._active_threshold,
            mean_score=self._mean_score,
            std_score=self._std_score,
            in_conservative_mode=self._in_conservative_mode,
        )
    
    def reset(self) -> None:
        """Reset calibration state."""
        self._frames_collected = 0
        self._is_calibrated = False
        self._frozen_threshold = None
        self._active_threshold = None
        self._in_conservative_mode = True
        self._freeze_detected_during_calibration = False
        self._warning_counter = 0
        self._emit_status()