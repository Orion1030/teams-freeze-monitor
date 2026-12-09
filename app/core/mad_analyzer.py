from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

LOG = logging.getLogger(__name__)


@dataclass
class MADResult:
    """Result of MAD analysis on a frame."""
    score: float | None             # Mean absolute difference vs previous valid frame; None if unavailable
    block_scores: np.ndarray | None  # Per-block MAD scores (grid_h, grid_w), or None
    timestamp: float
    processing_ms: float
    roi_valid: bool
    roi_reason: str = ""


class MADAnalyzer:
    """
    Synchronous block-based Mean Absolute Difference analyzer.

    Downsamples the frame to 96x56, divides it into 8x8 blocks
    (12x7 grid) and computes the MAD against the previous *valid*
    frame. The input frame is never mutated.

    The comparison baseline advances only on valid frames.
    `reset_baseline()` makes the next valid frame return score=None.
    """

    TARGET_W = 96
    TARGET_H = 56  # 7 * 8 = 56 (divisible by BLOCK_H)
    BLOCK_W = 8
    BLOCK_H = 8
    GRID_W = TARGET_W // BLOCK_W  # 12
    GRID_H = TARGET_H // BLOCK_H  # 7

    MIN_ASPECT_RATIO = 0.5
    MAX_ASPECT_RATIO = 2.0
    MAX_BLANK_FRACTION = 0.95
    MIN_EDGE_DENSITY = 0.01

    def __init__(self):
        self._prev_valid_gray: Optional[np.ndarray] = None

    def reset_baseline(self) -> None:
        """Forget the previous valid frame; next valid frame yields score=None."""
        self._prev_valid_gray = None

    # Backwards-friendly alias
    def reset(self) -> None:
        self.reset_baseline()

    def analyze(self, frame: np.ndarray) -> MADResult:
        start = time.perf_counter()

        def done(score, blocks, valid, reason):
            return MADResult(
                score=score,
                block_scores=blocks,
                timestamp=time.time(),
                processing_ms=(time.perf_counter() - start) * 1000,
                roi_valid=valid,
                roi_reason=reason,
            )

        gray = self._preprocess(frame)
        roi_valid, roi_reason = self._check_roi_validity(gray)

        if not roi_valid:
            # Baseline does NOT advance on invalid frames.
            return done(None, None, False, roi_reason)

        if self._prev_valid_gray is None:
            self._prev_valid_gray = gray
            return done(None, np.zeros((self.GRID_H, self.GRID_W), dtype=np.float32), True, roi_reason)

        block_scores = self._compute_block_mad(gray, self._prev_valid_gray)
        self._prev_valid_gray = gray
        return done(float(np.mean(block_scores)), block_scores, True, roi_reason)

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        """Convert to grayscale and downsample to 96x56. Never mutates input."""
        if frame.ndim == 3:
            if frame.shape[2] == 4:  # BGRA
                gray = (0.114 * frame[:, :, 0].astype(np.float32) +
                        0.587 * frame[:, :, 1].astype(np.float32) +
                        0.299 * frame[:, :, 2].astype(np.float32)).astype(np.uint8)
            elif frame.shape[2] == 3:  # BGR
                gray = (0.114 * frame[:, :, 0].astype(np.float32) +
                        0.587 * frame[:, :, 1].astype(np.float32) +
                        0.299 * frame[:, :, 2].astype(np.float32)).astype(np.uint8)
            else:
                gray = frame[:, :, 0].astype(np.uint8)
        else:
            gray = frame.astype(np.uint8)

        h, w = gray.shape
        if h != self.TARGET_H or w != self.TARGET_W:
            scale_h = h // self.TARGET_H
            scale_w = w // self.TARGET_W
            if scale_h >= 1 and scale_w >= 1 and scale_h > 1 or scale_w > 1:
                if scale_h >= 1 and scale_w >= 1:
                    gray = gray[:self.TARGET_H * scale_h, :self.TARGET_W * scale_w]
                    gray = gray.reshape(self.TARGET_H, scale_h, self.TARGET_W, scale_w)
                    gray = gray.mean(axis=(1, 3)).astype(np.uint8)
                else:
                    gray = self._resize(gray)
            else:
                gray = self._resize(gray)

        return gray

    def _resize(self, gray: np.ndarray) -> np.ndarray:
        try:
            import cv2
            return cv2.resize(gray, (self.TARGET_W, self.TARGET_H),
                              interpolation=cv2.INTER_AREA)
        except ImportError:
            h, w = gray.shape
            gray = gray[::max(1, h // self.TARGET_H), ::max(1, w // self.TARGET_W)]
            return gray[:self.TARGET_H, :self.TARGET_W]

    def _check_roi_validity(self, gray: np.ndarray) -> Tuple[bool, str]:
        """Check if the (downsampled) frame is valid for analysis."""
        h, w = gray.shape

        aspect = w / h if h > 0 else 0
        if aspect < self.MIN_ASPECT_RATIO or aspect > self.MAX_ASPECT_RATIO:
            return False, f"aspect_ratio_{aspect:.2f}"

        flat = gray.flatten()
        if flat.size == 0:
            return False, "empty"
        min_val, max_val = int(flat.min()), int(flat.max())
        if max_val - min_val < 10:
            return False, "low_dynamic_range"

        black_frac = float(np.sum(gray < 10)) / flat.size
        if black_frac > self.MAX_BLANK_FRACTION:
            return False, f"near_black_{black_frac:.2f}"

        gx = np.abs(np.diff(gray.astype(np.int16), axis=1))
        gy = np.abs(np.diff(gray.astype(np.int16), axis=0))
        edge_density = (float(np.mean(gx)) + float(np.mean(gy))) / 255.0 if gx.size and gy.size else 0.0
        if edge_density < self.MIN_EDGE_DENSITY:
            return False, f"low_edge_density_{edge_density:.4f}"

        return True, "valid"

    def _compute_block_mad(self, curr: np.ndarray, prev: np.ndarray) -> np.ndarray:
        if curr.shape != prev.shape:
            return np.zeros((self.GRID_H, self.GRID_W), dtype=np.float32)

        diff = np.abs(curr.astype(np.int16) - prev.astype(np.int16))
        diff_blocks = diff.reshape(
            self.GRID_H, self.BLOCK_H, self.GRID_W, self.BLOCK_W
        )
        return diff_blocks.mean(axis=(1, 3)).astype(np.float32)
