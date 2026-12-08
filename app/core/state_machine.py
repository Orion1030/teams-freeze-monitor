from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional
from datetime import datetime


class CaptureState(Enum):
    """Capture health states."""
    CAPTURING = "CAPTURING"           # Frames arriving normally
    UNAVAILABLE = "UNAVAILABLE"       # No frames (minimized, occluded, device lost)
    ERROR = "ERROR"                   # Capture pipeline error


class ROIState(Enum):
    """ROI validity states."""
    VALID = "VALID"                   # ROI passes all validity checks
    INVALID = "INVALID"               # ROI fails validity (aspect, blank, edge density)
    UNKNOWN = "UNKNOWN"               # Not enough data yet


class FreezeState(Enum):
    """Freeze detection states."""
    ACTIVE = "ACTIVE"                 # Video appears live (score > active_thresh)
    FROZEN = "FROZEN"                 # Video appears frozen (score < frozen_thresh)
    UNCERTAIN = "UNCERTAIN"           # Between thresholds, or calibration incomplete


class OverlayState(Enum):
    """Overlay display states."""
    HIDDEN = "HIDDEN"                 # No overlay shown
    FROZEN_OVERLAY = "FROZEN_OVERLAY" # Frozen frame displayed
    STALE_OVERLAY = "STALE_OVERLAY"   # Cached frame expired, showing stale indicator


@dataclass
class StateSnapshot:
    """Complete state snapshot at a point in time."""
    timestamp: datetime
    capture_state: CaptureState
    roi_state: ROIState
    freeze_state: FreezeState
    overlay_state: OverlayState
    mad_score: float
    accumulator: float
    calibrated: bool
    frozen_threshold: Optional[float]
    active_threshold: Optional[float]
    dwell_frames: int
    cache_age_ms: Optional[int]
    
    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp.isoformat(),
            "capture_state": self.capture_state.value,
            "roi_state": self.roi_state.value,
            "freeze_state": self.freeze_state.value,
            "overlay_state": self.overlay_state.value,
            "mad_score": self.mad_score,
            "accumulator": self.accumulator,
            "calibrated": self.calibrated,
            "frozen_threshold": self.frozen_threshold,
            "active_threshold": self.active_threshold,
            "dwell_frames": self.dwell_frames,
            "cache_age_ms": self.cache_age_ms,
        }


@dataclass
class Transition:
    """State transition record."""
    from_state: FreezeState
    to_state: FreezeState
    reason: str
    timestamp: datetime
    show_overlay: bool = False
    hide_overlay: bool = False
    cache_frame: bool = False  # Whether to cache current frame as frozen
    expire_cache: bool = False


class FreezeStateMachine:
    """
    Freeze detection state machine implementing the architecture from the assessment.
    
    Key features:
    - Asymmetric accumulator (slow increment, fast decrement)
    - Dual-gate activation (score threshold AND dwell frames)
    - Capture health separation (UNAVAILABLE != FROZEN)
    - ROI validity gating
    - Cache expiry handling during FrozenOverlay
    - Calibration mode with conservative monitoring
    """
    
    def __init__(
        self,
        frozen_threshold: Optional[float] = None,
        active_threshold: Optional[float] = None,
        freeze_dwell_frames: int = 8,      # Frames at low score to trigger freeze
        recovery_dwell_frames: int = 4,    # Frames at high score to recover
        max_accumulator: float = 100.0,
        increment_rate: float = 2.0,       # Per frame when frozen
        decrement_rate: float = 8.0,       # Per frame when active (asymmetric)
        cache_expiry_ms: int = 30000,      # 30 seconds max cache age
        calibration_frames: int = 60,
    ):
        # Thresholds (None = use calibrated values)
        self._frozen_threshold = frozen_threshold
        self._active_threshold = active_threshold
        
        # Dwell requirements (dual-gate)
        self._freeze_dwell = freeze_dwell_frames
        self._recovery_dwell = recovery_dwell_frames
        
        # Accumulator parameters (asymmetric)
        self._max_accumulator = max_accumulator
        self._increment = increment_rate
        self._decrement = decrement_rate
        
        # Cache expiry
        self._cache_expiry_ms = cache_expiry_ms
        
        # Calibration
        self._calibration_frames = calibration_frames
        
        # State
        self._freeze_state = FreezeState.ACTIVE
        self._overlay_state = OverlayState.HIDDEN
        self._accumulator = 0.0
        self._dwell_counter = 0
        self._last_frame_time: Optional[datetime] = None
        self._cached_frame_time: Optional[datetime] = None
        self._cached_frame: Optional[object] = None
        self._calibrated = False
        self._calibration_frame_count = 0
        
        # History for logging
        self._transitions: list[Transition] = []
        
    def process_frame(
        self,
        mad_score: float,
        roi_valid: bool,
        capture_state: CaptureState,
        current_frame: Optional[object] = None,
        timestamp: Optional[datetime] = None,
    ) -> Optional[Transition]:
        """
        Process a new frame and return any state transition.
        
        Args:
            mad_score: Current MAD score
            roi_valid: Whether ROI is valid for analysis
            capture_state: Current capture health
            current_frame: The frame data (for caching)
            timestamp: Frame timestamp
            
        Returns:
            Transition if state changed, None otherwise
        """
        ts = timestamp or datetime.now()
        self._last_frame_time = ts
        
        # Handle capture unavailability - resets freeze evidence but doesn't trigger freeze
        if capture_state == CaptureState.UNAVAILABLE:
            return self._handle_capture_unavailable(ts)
        
        if capture_state == CaptureState.ERROR:
            return self._handle_capture_error(ts)
        
        # Capture is healthy - process ROI and freeze detection
        if not roi_valid:
            return self._handle_roi_invalid(ts)
        
        # ROI is valid - process freeze detection
        return self._process_freeze_detection(mad_score, current_frame, ts)
    
    def _handle_capture_unavailable(self, ts: datetime) -> Optional[Transition]:
        """Capture unavailable (minimized, occluded, device lost).
        
        This is NOT a freeze - it's a capture issue. Reset freeze evidence
        but don't trigger overlay. If overlay is showing, keep it but mark stale.
        """
        # Reset accumulator on capture loss (conservative)
        if self._accumulator > 0:
            self._accumulator = 0.0
            self._dwell_counter = 0
            
        # If we were in FROZEN state, stay there but note capture issue
        # Overlay remains showing but cache may age
        return None
    
    def _handle_capture_error(self, ts: datetime) -> Optional[Transition]:
        """Capture pipeline error."""
        self._accumulator = 0.0
        self._dwell_counter = 0
        return None
    
    def _handle_roi_invalid(self, ts: datetime) -> Optional[Transition]:
        """ROI invalid (wrong aspect, blank, low edges).
        
        Reset freeze evidence - can't trust analysis on invalid ROI.
        """
        if self._accumulator > 0 or self._dwell_counter > 0:
            self._accumulator = 0.0
            self._dwell_counter = 0
            # If we were FROZEN, we lose confidence
            if self._freeze_state == FreezeState.FROZEN:
                return self._transition_to(FreezeState.UNCERTAIN, "roi_invalid", ts)
        return None
    
    def _process_freeze_detection(
        self,
        mad_score: float,
        current_frame: Optional[object],
        ts: datetime,
    ) -> Optional[Transition]:
        """Core freeze detection logic with dual-gate and asymmetric accumulator."""
        
        # Update calibration
        if not self._calibrated:
            self._calibration_frame_count += 1
            # Thresholds will be set by analyzer when calibrated
            if self._frozen_threshold is not None and self._active_threshold is not None:
                self._calibrated = True
        
        # Use provided or calibrated thresholds
        frozen_thresh = self._frozen_threshold
        active_thresh = self._active_threshold
        
        if frozen_thresh is None or active_thresh is None:
            # Not calibrated yet - conservative defaults
            frozen_thresh = 2.0
            active_thresh = 5.0
        
        # Determine instantaneous freeze state
        is_frozen_now = mad_score < frozen_thresh
        is_active_now = mad_score > active_thresh
        
        if is_frozen_now:
            # Frozen evidence accumulates
            self._accumulator = min(self._max_accumulator, 
                                   self._accumulator + self._increment)
            
            if self._freeze_state != FreezeState.FROZEN:
                self._dwell_counter += 1
                # Dual-gate: need both low score AND dwell
                if self._dwell_counter >= self._freeze_dwell:
                    return self._transition_to_frozen(current_frame, ts, 
                        f"score={mad_score:.2f}<{frozen_thresh:.2f} dwell={self._dwell_counter}")
            else:
                # Already frozen, reset dwell
                self._dwell_counter = 0
                
        elif is_active_now:
            # Active evidence - fast decrement (asymmetric)
            self._accumulator = max(0.0, self._accumulator - self._decrement)
            
            if self._freeze_state == FreezeState.FROZEN:
                self._dwell_counter += 1
                # Recovery dual-gate: need high score AND dwell
                if self._dwell_counter >= self._recovery_dwell:
                    return self._transition_to(FreezeState.ACTIVE, 
                        f"recovery score={mad_score:.2f}>{active_thresh:.2f} dwell={self._dwell_counter}", 
                        ts, hide_overlay=True, expire_cache=True)
            else:
                self._dwell_counter = 0
                if self._freeze_state != FreezeState.ACTIVE:
                    return self._transition_to(FreezeState.ACTIVE, 
                        f"active score={mad_score:.2f}", ts)
                    
        else:
            # Uncertain zone (between thresholds)
            self._dwell_counter = 0
            if self._freeze_state not in (FreezeState.FROZEN, FreezeState.UNCERTAIN):
                return self._transition_to(FreezeState.UNCERTAIN, 
                    f"uncertain score={mad_score:.2f}", ts)
        
        return None
    
    def _transition_to_frozen(
        self,
        current_frame: Optional[object],
        ts: datetime,
        reason: str,
    ) -> Transition:
        """Transition to FROZEN state with frame caching."""
        self._dwell_counter = 0
        self._cached_frame = current_frame
        self._cached_frame_time = ts
        
        return self._transition_to(
            FreezeState.FROZEN, reason, ts,
            show_overlay=True,
            cache_frame=True
        )
    
    def _transition_to(
        self,
        new_state: FreezeState,
        reason: str,
        ts: datetime,
        show_overlay: bool = False,
        hide_overlay: bool = False,
        cache_frame: bool = False,
        expire_cache: bool = False,
    ) -> Transition:
        old_state = self._freeze_state
        self._freeze_state = new_state
        
        if new_state == FreezeState.FROZEN:
            self._overlay_state = OverlayState.FROZEN_OVERLAY
        elif new_state == FreezeState.ACTIVE:
            self._overlay_state = OverlayState.HIDDEN
            
        trans = Transition(
            from_state=old_state,
            to_state=new_state,
            reason=reason,
            timestamp=ts,
            show_overlay=show_overlay,
            hide_overlay=hide_overlay,
            cache_frame=cache_frame,
            expire_cache=expire_cache,
        )
        return trans
    
    def check_cache_expiry(self, ts: Optional[datetime] = None) -> Optional[Transition]:
        """Check if cached frame has expired during FrozenOverlay."""
        if self._overlay_state != OverlayState.FROZEN_OVERLAY:
            return None
            
        if self._cached_frame_time is None:
            return None
            
        ts = ts or datetime.now()
        age_ms = (ts - self._cached_frame_time).total_seconds() * 1000
        
        if age_ms >= self._cache_expiry_ms:
            # Cache expired - transition to stale overlay
            self._overlay_state = OverlayState.STALE_OVERLAY
            return Transition(
                from_state=self._freeze_state,
                to_state=self._freeze_state,
                reason=f"cache_expired_age_{age_ms:.0f}ms",
                timestamp=ts,
                hide_overlay=False,  # Keep showing but mark stale
                expire_cache=True,
            )
        return None
    
    def get_snapshot(self, mad_score: float = 0.0) -> 'StateSnapshot':
        """Get current state snapshot."""
        cache_age = None
        if self._cached_frame_time:
            cache_age = int((datetime.now() - self._cached_frame_time).total_seconds() * 1000)
            
        return StateSnapshot(
            timestamp=datetime.now(),
            capture_state=CaptureState.CAPTURING,  # Would be passed in real usage
            roi_state=ROIState.VALID,
            freeze_state=self._freeze_state,
            overlay_state=self._overlay_state,
            mad_score=mad_score,
            accumulator=self._accumulator,
            calibrated=self._calibrated,
            frozen_threshold=self._frozen_threshold,
            active_threshold=self._active_threshold,
            dwell_frames=self._dwell_counter,
            cache_age_ms=cache_age,
        )
    
    def update_thresholds(self, frozen_thresh: float, active_thresh: float) -> None:
        """Update thresholds from calibration."""
        self._frozen_threshold = frozen_thresh
        self._active_threshold = active_thresh
        if self._frozen_threshold is not None and self._active_threshold is not None:
            self._calibrated = True
    
    def get_overlay_state(self) -> OverlayState:
        return self._overlay_state
    
    def get_freeze_state(self) -> FreezeState:
        return self._freeze_state
    
    def get_accumulator(self) -> float:
        return self._accumulator
    
    def is_calibrated(self) -> bool:
        return self._calibrated
    
    def get_cached_frame(self) -> Optional[object]:
        return self._cached_frame
    
    def get_cached_frame_age_ms(self) -> Optional[int]:
        if self._cached_frame_time is None:
            return None
        return int((datetime.now() - self._cached_frame_time).total_seconds() * 1000)
    
    def reset(self) -> None:
        """Full reset."""
        self._freeze_state = FreezeState.ACTIVE
        self._overlay_state = OverlayState.HIDDEN
        self._accumulator = 0.0
        self._dwell_counter = 0
        self._cached_frame = None
        self._cached_frame_time = None
        self._calibrated = False
        self._calibration_frame_count = 0