from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, Qt, QRect, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.core.state_machine import OverlayState
from app.utils.windows import exclude_from_capture, set_click_through

LOG = logging.getLogger(__name__)


@dataclass
class FrozenFrame:
    """Cached frozen frame with metadata."""
    pixmap: QPixmap
    timestamp: float
    source_rect: QRect
    monitor_geometry: QRect


class FrozenOverlay(QWidget):
    """
    Transparent, click-through overlay that displays the frozen frame.
    
    Features:
    - Frameless, always-on-top, tool window
    - Click-through support (configurable)
    - Capture exclusion (WDA_EXCLUDEFROMCAPTURE)
    - Stale frame indication when cache expires
    - Per-monitor DPI awareness
    - Emergency hotkey support
    """
    
    # Signals
    visibility_changed = Signal(bool)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        
        # Window flags for overlay behavior
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool |
            Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        
        # State
        self._frozen_frame: Optional[FrozenFrame] = None
        self._overlay_state = OverlayState.HIDDEN
        self._click_through = True
        self._capture_excluded = False
        self._stale_indicator_enabled = True
        
        # Stale indicator timer
        self._stale_timer = QTimer(self)
        self._stale_timer.timeout.connect(self.update)
        self._stale_timer.start(1000)  # Update stale indicator every second
        
        # Font for stale text
        self._stale_font = QFont("Segoe UI", 10, QFont.Weight.Bold)
        
    def configure(
        self,
        monitor_geometry: QRect,
        click_through: bool = True,
        stale_indicator: bool = True,
    ) -> None:
        """Configure overlay for a specific monitor."""
        self._monitor_geometry = monitor_geometry
        self._click_through = click_through
        self._stale_indicator_enabled = stale_indicator
        
        # Set geometry to cover the entire monitor
        self.setGeometry(monitor_geometry)
        
        # Apply click-through
        set_click_through(self, click_through)
        
        # Apply capture exclusion
        self._capture_excluded = exclude_from_capture(self)
        if not self._capture_excluded:
            LOG.warning("Overlay capture exclusion unavailable")
    
    def show_frozen(self, frame: QImage, source_rect: QRect, monitor_geometry: QRect) -> None:
        """Display a frozen frame."""
        # Convert to pixmap for efficient rendering
        pixmap = QPixmap.fromImage(frame)
        
        self._frozen_frame = FrozenFrame(
            pixmap=pixmap,
            timestamp=time.time(),
            source_rect=source_rect,
            monitor_geometry=monitor_geometry,
        )
        
        self._overlay_state = OverlayState.FROZEN_OVERLAY
        self.show()
        self.raise_()
        self.visibility_changed.emit(True)
        LOG.info("Frozen overlay displayed")
    
    def hide_overlay(self) -> None:
        """Hide the overlay."""
        if self._overlay_state != OverlayState.HIDDEN:
            self._overlay_state = OverlayState.HIDDEN
            self._frozen_frame = None
            self.hide()
            self.visibility_changed.emit(False)
            LOG.info("Frozen overlay hidden")
    
    def set_stale(self, stale: bool) -> None:
        """Mark overlay as stale (cache expired)."""
        if stale and self._overlay_state == OverlayState.FROZEN_OVERLAY:
            self._overlay_state = OverlayState.STALE_OVERLAY
        elif not stale and self._overlay_state == OverlayState.STALE_OVERLAY:
            self._overlay_state = OverlayState.FROZEN_OVERLAY
        self.update()
    
    def get_cache_age_ms(self) -> Optional[int]:
        """Get age of cached frame in milliseconds."""
        if self._frozen_frame is None:
            return None
        return int((time.time() - self._frozen_frame.timestamp) * 1000)
    
    def paintEvent(self, event) -> None:
        """Paint the frozen frame with optional stale indicator."""
        if self._frozen_frame is None:
            return
            
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        
        # Draw the frozen frame
        pixmap = self._frozen_frame.pixmap
        target_rect = self.rect()
        
        # Scale to fit monitor while preserving aspect ratio
        scaled = pixmap.scaled(
            target_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        
        # Center the scaled image
        x = (target_rect.width() - scaled.width()) // 2
        y = (target_rect.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)
        
        # Draw stale indicator if needed
        if self._overlay_state == OverlayState.STALE_OVERLAY and self._stale_indicator_enabled:
            self._draw_stale_indicator(painter, target_rect)
    
    def _draw_stale_indicator(self, painter: QPainter, rect: QRect) -> None:
        """Draw a stale frame indicator overlay."""
        # Semi-transparent dark overlay
        painter.fillRect(rect, QColor(0, 0, 0, 120))
        
        # Warning text
        age_ms = self.get_cache_age_ms() or 0
        age_sec = age_ms / 1000
        text = f"⚠ FROZEN FRAME STALE — {age_sec:.0f}s old"
        
        painter.setFont(self._stale_font)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 2))
        
        # Draw with outline for visibility
        text_rect = painter.fontMetrics().boundingRect(text)
        text_x = (rect.width() - text_rect.width()) // 2
        text_y = (rect.height() + text_rect.height()) // 2
        
        # Outline
        for dx, dy in [(-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, -2), (-2, 2), (2, 2)]:
            painter.setPen(QPen(QColor(0, 0, 0, 200), 2))
            painter.drawText(text_x + dx, text_y + dy, text)
        
        # Main text
        painter.setPen(QPen(QColor(255, 255, 255, 230), 2))
        painter.drawText(text_x, text_y, text)
        
        # Subtitle
        sub_text = "Connection may have recovered — waiting for confirmation"
        sub_font = QFont("Segoe UI", 9)
        painter.setFont(sub_font)
        sub_rect = painter.fontMetrics().boundingRect(sub_text)
        sub_x = (rect.width() - sub_rect.width()) // 2
        sub_y = text_y + 30
        for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            painter.setPen(QPen(QColor(0, 0, 0, 180), 1))
            painter.drawText(sub_x + dx, sub_y + dy, sub_text)
        painter.setPen(QPen(QColor(200, 200, 200, 200), 1))
        painter.drawText(sub_x, sub_y, sub_text)
    
    def is_visible(self) -> bool:
        return self._overlay_state != OverlayState.HIDDEN
    
    def get_state(self) -> OverlayState:
        return self._overlay_state
    
    def closeEvent(self, event) -> None:
        self._stale_timer.stop()
        super().closeEvent(event)


class OverlayController(QObject):
    """
    Controller that manages the frozen overlay lifecycle based on state machine transitions.
    """
    overlay_visibility_changed = Signal(bool)
    stale_state_changed = Signal(bool)
    
    def __init__(self, monitor_geometry: QRect, click_through: bool = True):
        super().__init__()
        self._overlay = FrozenOverlay()
        self._overlay.configure(monitor_geometry, click_through)
        self._overlay.visibility_changed.connect(self.overlay_visibility_changed.emit)
        self._current_frozen_frame: Optional[QImage] = None
        
    def handle_transition(self, transition) -> None:
        """Handle a state machine transition."""
        from app.core.state_machine import OverlayState
        
        if transition.show_overlay and transition.cache_frame:
            # Show frozen frame - the frame should be provided by the caller
            if self._current_frozen_frame is not None:
                # We need the monitor geometry and source rect
                # This will be set by the main controller
                pass
                
        if transition.hide_overlay:
            self._overlay.hide_overlay()
            
        if transition.expire_cache:
            self._overlay.set_stale(True)
    
    def show_frozen_frame(
        self,
        frame: QImage,
        source_rect,
        monitor_geometry
    ) -> None:
        """Show a frozen frame."""
        self._current_frozen_frame = frame
        self._overlay.show_frozen(frame, source_rect, monitor_geometry)
    
    def hide(self) -> None:
        self._overlay.hide_overlay()
    
    def set_stale(self, stale: bool) -> None:
        self._overlay.set_stale(stale)
        self.stale_state_changed.emit(stale)
    
    def get_overlay(self) -> FrozenOverlay:
        return self._overlay
    
    def is_visible(self) -> bool:
        return self._overlay.is_visible()
    
    def shutdown(self) -> None:
        self._overlay.close()