from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

LOG = logging.getLogger(__name__)


@dataclass
class MADResult:
    """Result of MAD analysis on a frame."""
    score: float                    # Mean absolute difference (0.0 - 255.0)
    block_scores: np.ndarray        # Per-block MAD scores (grid_h, grid_w)
    timestamp: float
    processing_ms: float
    roi_valid: bool
    roi_reason: str = ""


@dataclass
class CalibrationState:
    """Calibration statistics for adaptive thresholding."""
    samples: int = 0
    mean_score: float = 0.0
    std_score: float = 0.0
    min_score: float = 255.0
    max_score: float = 0.0
    frozen_baseline: Optional[float] = None
    active_baseline: Optional[float] = None
    is_calibrated: bool = False


class BlockMADAnalyzer:
    """
    Block-based Mean Absolute Difference analyzer for visual freeze detection.
    
    Downsamples frame to 96x54, divides into 8x8 blocks (12x7 grid),
    computes MAD between consecutive frames per block.
    """
    
    # Analysis parameters
    TARGET_W = 96
    TARGET_H = 56  # 7 * 8 = 56 (divisible by BLOCK_H)
    BLOCK_W = 8
    BLOCK_H = 8
    GRID_W = TARGET_W // BLOCK_W  # 12
    GRID_H = TARGET_H // BLOCK_H  # 7
    
    # ROI validity thresholds
    MIN_ASPECT_RATIO = 0.5
    MAX_ASPECT_RATIO = 2.0
    MAX_BLANK_FRACTION = 0.95
    MIN_EDGE_DENSITY = 0.01
    
    def __init__(self):
        self._prev_frame: Optional[np.ndarray] = None
        self._calibration = CalibrationState()
        self._calibration_samples_needed = 60  # ~2 seconds at 30fps
        self._freeze_threshold: Optional[float] = None
        self._active_threshold: Optional[float] = None
        
    def analyze(self, frame: np.ndarray) -> MADResult:
        """
        Analyze a frame for visual freeze.
        
        Args:
            frame: BGRA numpy array (H, W, 4) or similar
            
        Returns:
            MADResult with score, per-block scores, and ROI validity
        """
        start = time.perf_counter()
        
        # Convert to grayscale and downsample
        gray = self._preprocess(frame)
        
        # Check ROI validity
        roi_valid, roi_reason = self._check_roi_validity(gray)
        
        if self._prev_frame is None:
            self._prev_frame = gray
            return MADResult(
                score=0.0,
                block_scores=np.zeros((self.GRID_H, self.GRID_W), dtype=np.float32),
                timestamp=time.time(),
                processing_ms=(time.perf_counter() - start) * 1000,
                roi_valid=roi_valid,
                roi_reason=roi_reason
            )
        
        # Compute block MAD
        block_scores = self._compute_block_mad(gray, self._prev_frame)
        self._prev_frame = gray
        
        # Overall score is mean of block scores
        score = float(np.mean(block_scores))
        
        # Update calibration
        self._update_calibration(score, roi_valid)
        
        return MADResult(
            score=score,
            block_scores=block_scores,
            timestamp=time.time(),
            processing_ms=(time.perf_counter() - start) * 1000,
            roi_valid=roi_valid,
            roi_reason=roi_reason
        )
    
    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        """Convert to grayscale and downsample to 96x54."""
        # Handle different input formats
        if frame.ndim == 3:
            if frame.shape[2] == 4:  # BGRA
                # Convert to grayscale using luminance formula
                gray = (0.114 * frame[:, :, 0] + 
                       0.587 * frame[:, :, 1] + 
                       0.299 * frame[:, :, 2]).astype(np.uint8)
            elif frame.shape[2] == 3:  # BGR
                gray = (0.114 * frame[:, :, 0] + 
                       0.587 * frame[:, :, 1] + 
                       0.299 * frame[:, :, 2]).astype(np.uint8)
            else:
                gray = frame[:, :, 0].astype(np.uint8)
        else:
            gray = frame.astype(np.uint8)
        
        # Downsample using simple averaging (fast)
        h, w = gray.shape
        if h != self.TARGET_H or w != self.TARGET_W:
            # Use block averaging for fast downsample
            scale_h = h // self.TARGET_H
            scale_w = w // self.TARGET_W
            if scale_h > 1 and scale_w > 1:
                gray = gray[:self.TARGET_H * scale_h, :self.TARGET_W * scale_w]
                gray = gray.reshape(self.TARGET_H, scale_h, self.TARGET_W, scale_w)
                gray = gray.mean(axis=(1, 3)).astype(np.uint8)
            else:
                # Use OpenCV-style resize if available, otherwise simple decimation
                try:
                    import cv2
                    gray = cv2.resize(gray, (self.TARGET_W, self.TARGET_H), 
                                    interpolation=cv2.INTER_AREA)
                except ImportError:
                    # Simple decimation
                    gray = gray[::max(1, h//self.TARGET_H), ::max(1, w//self.TARGET_W)]
                    gray = gray[:self.TARGET_H, :self.TARGET_W]
        
        return gray
    
    def _check_roi_validity(self, gray: np.ndarray) -> Tuple[bool, str]:
        """Check if the ROI is valid for analysis."""
        h, w = gray.shape
        
        # Aspect ratio check
        aspect = w / h if h > 0 else 0
        if aspect < self.MIN_ASPECT_RATIO or aspect > self.MAX_ASPECT_RATIO:
            return False, f"aspect_ratio_{aspect:.2f}"
        
        # Blank/near-uniform check (fraction of pixels at min or max)
        flat = gray.flatten()
        min_val, max_val = flat.min(), flat.max()
        if max_val - min_val < 10:  # Very low dynamic range
            return False, "low_dynamic_range"
        
        # Near-black fraction
        black_frac = np.sum(gray < 10) / flat.size
        if black_frac > self.MAX_BLANK_FRACTION:
            return False, f"near_black_{black_frac:.2f}"
        
        # Edge density check (simple gradient)
        gx = np.abs(np.diff(gray.astype(np.int16), axis=1))
        gy = np.abs(np.diff(gray.astype(np.int16), axis=0))
        edge_density = (np.mean(gx) + np.mean(gy)) / 255.0
        if edge_density < self.MIN_EDGE_DENSITY:
            return False, f"low_edge_density_{edge_density:.4f}"
        
        return True, "valid"
    
    def _compute_block_mad(self, curr: np.ndarray, prev: np.ndarray) -> np.ndarray:
        """Compute MAD per 8x8 block."""
        # Ensure same shape
        if curr.shape != prev.shape:
            return np.zeros((self.GRID_H, self.GRID_W), dtype=np.float32)
        
        # Absolute difference
        diff = np.abs(curr.astype(np.int16) - prev.astype(np.int16))
        
        # Block averaging
        # Reshape to (grid_h, block_h, grid_w, block_w)
        diff_blocks = diff.reshape(
            self.GRID_H, self.BLOCK_H, self.GRID_W, self.BLOCK_W
        )
        # Mean over block dimensions
        block_mad = diff_blocks.mean(axis=(1, 3))
        
        return block_mad.astype(np.float32)
    
    def _update_calibration(self, score: float, roi_valid: bool) -> None:
        """Update calibration statistics."""
        if not roi_valid:
            return
            
        cal = self._calibration
        cal.samples += 1
        
        # Running mean/std (Welford's algorithm)
        delta = score - cal.mean_score
        cal.mean_score += delta / cal.samples
        delta2 = score - cal.mean_score
        cal.std_score = np.sqrt(
            ((cal.samples - 1) * cal.std_score**2 + delta * delta2) / cal.samples
        ) if cal.samples > 1 else 0.0
        
        cal.min_score = min(cal.min_score, score)
        cal.max_score = max(cal.max_score, score)
        
        # Set thresholds after enough samples
        if cal.samples >= self._calibration_samples_needed and not cal.is_calibrated:
            cal.is_calibrated = True
            # Frozen threshold: mean - 1.5*std (lower = more sensitive to freeze)
            # Active threshold: mean + 1.0*std (higher = more tolerant)
            cal.frozen_baseline = max(0.5, cal.mean_score - 1.5 * cal.std_score)
            cal.active_baseline = cal.mean_score + 1.0 * cal.std_score
            self._freeze_threshold = cal.frozen_baseline
            self._active_threshold = cal.active_baseline
            LOG.info(f"Calibrated: frozen_thresh={self._freeze_threshold:.2f}, "
                    f"active_thresh={self._active_threshold:.2f}, "
                    f"mean={cal.mean_score:.2f}, std={cal.std_score:.2f}")
    
    def is_frozen(self, score: float) -> bool:
        """Check if score indicates frozen state."""
        if self._freeze_threshold is None:
            return score < 2.0  # Default conservative
        return score < self._freeze_threshold
    
    def is_active(self, score: float) -> bool:
        """Check if score indicates active video."""
        if self._active_threshold is None:
            return score > 5.0  # Default conservative
        return score > self._active_threshold
    
    def get_calibration_status(self) -> dict:
        cal = self._calibration
        return {
            "samples": cal.samples,
            "needed": self._calibration_samples_needed,
            "is_calibrated": cal.is_calibrated,
            "mean_score": cal.mean_score,
            "std_score": cal.std_score,
            "frozen_threshold": self._freeze_threshold,
            "active_threshold": self._active_threshold,
        }
    
    def reset(self) -> None:
        """Reset analyzer state."""
        self._prev_frame = None
        self._calibration = CalibrationState()
        self._freeze_threshold = None
        self._active_threshold = None


class MADAnalyzer(QObject):
    """
    Qt-friendly wrapper for BlockMADAnalyzer that emits results via signals.
    """
    analysis_complete = Signal(object)  # MADResult
    
    def __init__(self):
        super().__init__()
        self._analyzer = BlockMADAnalyzer()
        
    def analyze(self, frame: np.ndarray) -> None:
        result = self._analyzer.analyze(frame)
        self.analysis_complete.emit(result)
        
    def is_frozen(self, score: float) -> bool:
        return self._analyzer.is_frozen(score)
    
    def is_active(self, score: float) -> bool:
        return self._analyzer.is_active(score)
    
    def get_calibration_status(self) -> dict:
        return self._analyzer.get_calibration_status()
    
    def reset(self) -> None:
        self._analyzer.reset()