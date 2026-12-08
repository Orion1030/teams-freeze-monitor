from __future__ import annotations

import logging
from collections import deque
from datetime import datetime

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage

from app.core.ocr_engine import OCRError, RapidOCREngine
from app.core.pattern_matcher import DetectionPattern, MatchResult, PatternMatcher
from app.core.screen_capture import CaptureError, ScreenCapture, crop_ocr_region
from app.core.screenshot_manager import ScreenshotManager
from app.core.state_manager import ConnectionStateMachine, StateTransition
from app.core.teams_log_monitor import TeamsLogMonitor
from app.models.app_config import AppConfig
from app.models.connection_state import ConnectionState
from app.utils.windows import current_memory_mb

RECOVERY_POLL_SECONDS = 0.5
FAST_PROBE_WARM_THRESHOLD = 0.03

LOG = logging.getLogger(__name__)


class OCRWorker(QObject):
    finished = Signal(str, float, object)

    def __init__(self, threads: int = 0) -> None:
        super().__init__()
        self._engine: RapidOCREngine | None = None
        self._threads = max(0, int(threads))

    @Slot(object)
    def run_ocr(self, image: QImage) -> None:
        try:
            if self._engine is None:
                if self._threads:
                    import os

                    os.environ.setdefault("OMP_NUM_THREADS", str(self._threads))
                    os.environ.setdefault("ORT_NUM_THREADS", str(self._threads))
                self._engine = RapidOCREngine()
            result = self._engine.extract_text(image)
            self.finished.emit(result.text, result.duration_ms, None)
        except Exception as exc:
            self.finished.emit("", 0.0, exc)


class ConnectionMonitor(QObject):
    state_changed = Signal(str)
    stats_changed = Signal(dict)
    log_message = Signal(str)
    overlay_requested = Signal(object)
    overlay_hide_requested = Signal()
    prepare_capture = Signal()
    capture_finished = Signal()
    ocr_requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = AppConfig()
        self.capture = ScreenCapture()
        self.screenshots = ScreenshotManager()
        self.state_machine = ConnectionStateMachine()
        self.matcher = PatternMatcher(
            self.config.disconnection_patterns, self.config.recovery_patterns
        )
        self.teams_log = TeamsLogMonitor()
        self.teams_log.pattern_matched.connect(self._on_teams_log_match)
        self.teams_log.log_message.connect(self._emit_log)
        self.capture_timer = QTimer(self)
        self.ocr_timer = QTimer(self)
        self.capture_timer.timeout.connect(self._capture_tick)
        self.ocr_timer.timeout.connect(self._ocr_tick)

        # OCR fully disabled: no worker thread.
        # self.ocr_thread = QThread(self)
        # self.ocr_worker = OCRWorker(self.config.ocr_threads)
        # self.ocr_worker.moveToThread(self.ocr_thread)
        # self.ocr_requested.connect(
        #     self.ocr_worker.run_ocr, Qt.ConnectionType.QueuedConnection
        # )
        # self.ocr_worker.finished.connect(self._handle_ocr_finished)
        # self.ocr_thread.start()

        self.latest_capture: QImage | None = None
        self._pending_ocr_frame: QImage | None = None
        self.ocr_busy = False
        self.monitoring = False
        self.last_detected_pattern = ""
        self.last_capture_time = ""
        self.last_ocr_time = ""
        self.last_recovery_time = ""
        self.captures = 0
        self.ocr_count = 0
        self.skipped_ocr = 0
        self.last_capture_duration_ms = 0.0
        self.ocr_durations: deque[float] = deque(maxlen=50)

    def update_config(self, config: AppConfig) -> None:
        previous_threads = getattr(self, "config", None)
        previous_threads = previous_threads.ocr_threads if previous_threads is not None else config.ocr_threads
        self.config = config
        self.config.clamp()
        self.matcher = PatternMatcher(config.disconnection_patterns, config.recovery_patterns)
        self.state_machine.recovery_confirmation_count = config.recovery_confirmation_count
        if config.ocr_threads != previous_threads:
            # OCR fully disabled.
            # self._restart_ocr_worker()
            pass
        if config.teams_log_monitoring_enabled:
            self.teams_log.start()
        else:
            self.teams_log.stop()
        if self.monitoring:
            self._apply_timer_intervals()

    def _restart_ocr_worker(self) -> None:
        self.ocr_requested.disconnect()
        self.ocr_worker.finished.disconnect()
        self.ocr_thread.quit()
        self.ocr_thread.wait(3000)
        self.ocr_thread = QThread(self)
        self.ocr_worker = OCRWorker(self.config.ocr_threads)
        self.ocr_worker.moveToThread(self.ocr_thread)
        self.ocr_requested.connect(
            self.ocr_worker.run_ocr, Qt.ConnectionType.QueuedConnection
        )
        self.ocr_worker.finished.connect(self._handle_ocr_finished)
        self.ocr_thread.start()
        self.ocr_busy = False

    def start(self, config: AppConfig) -> None:
        self.update_config(config)
        self.monitoring = True
        self._emit_log("Monitoring started")
        self._apply_timer_intervals()
        self.capture_timer.start()
        self.ocr_timer.start()
        self._capture_tick()
        if self.config.teams_log_monitoring_enabled:
            self.teams_log.start()
        self.state_changed.emit(self.state_machine.state.value)
        self._emit_stats()

    def stop(self) -> None:
        self.capture_timer.stop()
        self.ocr_timer.stop()
        self.teams_log.stop()
        self.monitoring = False
        self.ocr_busy = False
        self.latest_capture = None
        self._pending_ocr_frame = None
        transition = self.state_machine.reset()
        self._apply_transition(transition)
        self._emit_log("Monitoring stopped")
        self._emit_stats()

    def pause(self, paused: bool) -> None:
        if paused:
            self.capture_timer.stop()
            self.ocr_timer.stop()
            self.teams_log.stop()
        elif self.monitoring:
            self._apply_timer_intervals()
            self.capture_timer.start()
            self.ocr_timer.start()
            if self.config.teams_log_monitoring_enabled:
                self.teams_log.start()
        transition = self.state_machine.set_paused(paused)
        self._apply_transition(transition)
        self._emit_log(transition.reason)
        self._emit_stats()

    def shutdown(self) -> None:
        self.capture_timer.stop()
        self.ocr_timer.stop()
        self.teams_log.stop()
        # OCR fully disabled.
        # self.ocr_thread.quit()
        # self.ocr_thread.wait(3000)

    def _apply_timer_intervals(self) -> None:
        fast = self.state_machine.state in (
            ConnectionState.DISCONNECTED,
            ConnectionState.RECOVERING,
        )
        capture = RECOVERY_POLL_SECONDS if fast else self.config.capture_interval_seconds
        ocr = RECOVERY_POLL_SECONDS if fast else self.config.ocr_interval_seconds
        self.capture_timer.setInterval(int(capture * 1000))
        self.ocr_timer.setInterval(int(ocr * 1000))

    def _capture_tick(self) -> None:
        self.prepare_capture.emit()
        try:
            frame = self.capture.capture_monitor(self.config.monitor_index)
        except CaptureError as exc:
            LOG.exception("Capture failed")
            transition = self.state_machine.set_error(str(exc))
            self._apply_transition(transition)
            self._emit_log(str(exc))
            return
        finally:
            self.capture_finished.emit()

        self.latest_capture = frame.image.copy()
        self.captures += 1
        self.last_capture_duration_ms = frame.duration_ms
        self.last_capture_time = frame.captured_at.strftime("%H:%M:%S")

        # --- No-OCR mode: drive detection and recovery entirely from the fast
        # color probe (and Teams log monitor). OCR is fully disabled. ---
        if not self.config.ocr_enabled:
            probe_hit = self._fast_banner_probe(self.latest_capture)
            if self.state_machine.state == ConnectionState.CONNECTED and probe_hit:
                fake_pattern = DetectionPattern(text="Fast color probe", is_regex=False)
                match = MatchResult(
                    kind="disconnect", pattern=fake_pattern, matched_text="fast color probe"
                )
                self.last_detected_pattern = fake_pattern.text
                transition = self.state_machine.process_detection(
                    match, ocr_success=True, timestamp=datetime.now()
                )
                if transition:
                    self._apply_transition(transition)
            elif self.state_machine.state in (
                ConnectionState.DISCONNECTED,
                ConnectionState.RECOVERING,
            ):
                if probe_hit:
                    fake_pattern = DetectionPattern(text="Fast color probe", is_regex=False)
                    match = MatchResult(
                        kind="disconnect", pattern=fake_pattern, matched_text="fast color probe"
                    )
                    transition = self.state_machine.process_detection(
                        match, ocr_success=True, timestamp=datetime.now()
                    )
                    if transition:
                        self._apply_transition(transition)
                else:
                    # Banner gone -> potential recovery; confirm via healthy count.
                    transition = self.state_machine.process_detection(
                        None, ocr_success=True, timestamp=datetime.now()
                    )
                    if transition:
                        self._apply_transition(transition)
            # Without OCR, preserve the raw capture as the valid screenshot.
            self.screenshots.update_from_capture(self.latest_capture, self.state_machine.state)
            LOG.debug("Screenshot captured in %.1f ms", frame.duration_ms)
            self._emit_stats()
            return

        # --- OCR enabled: fast probe gives early disconnect trigger; OCR handles
        # verified screenshots and recovery. ---
        if (
            self.state_machine.state == ConnectionState.CONNECTED
            and self._fast_banner_probe(self.latest_capture)
        ):
            fake_pattern = DetectionPattern(text="Fast color probe", is_regex=False)
            match = MatchResult(
                kind="disconnect", pattern=fake_pattern, matched_text="fast color probe"
            )
            self.last_detected_pattern = fake_pattern.text
            transition = self.state_machine.process_detection(
                match, ocr_success=True, timestamp=datetime.now()
            )
            if transition:
                self._apply_transition(transition)
        # Only trust a capture as a "valid" (frozen) screenshot once OCR has
        # verified it. Without OCR verification we fall back to raw capture.
        if not self.config.ocr_enabled:
            self.screenshots.update_from_capture(self.latest_capture, self.state_machine.state)
        LOG.debug("Screenshot captured in %.1f ms", frame.duration_ms)
        self._emit_stats()

    def _ocr_tick(self) -> None:
        # OCR fully disabled.
        return
        if not self.config.ocr_enabled or self.latest_capture is None:
            return
        if self.ocr_busy:
            self.skipped_ocr += 1
            self._emit_stats()
            return
        self.ocr_busy = True
        # Keep the full frame that this OCR result refers to so a verified
        # healthy frame can be preserved as the frozen screenshot.
        self._pending_ocr_frame = self.latest_capture.copy()
        image = crop_ocr_region(self.latest_capture, self.config.ocr_region)
        self.ocr_requested.emit(image)

    @Slot(str, float, object)
    def _handle_ocr_finished(self, text: str, duration_ms: float, error: object) -> None:
        self.ocr_busy = False
        # Ignore any OCR result that arrives after monitoring was stopped so a
        # late detection cannot raise the freeze overlay.
        if not self.monitoring:
            self._pending_ocr_frame = None
            return
        self.ocr_count += 1
        self.last_ocr_time = datetime.now().strftime("%H:%M:%S")

        if error is not None:
            LOG.warning("OCR failed: %s", error)
            self._emit_log(f"OCR failed: {error}")
            self._pending_ocr_frame = None
            self.state_machine.process_detection(None, ocr_success=False)
            self._emit_stats()
            return

        self.ocr_durations.append(duration_ms)
        disconnection_match = self.matcher.find_disconnection(text)
        if disconnection_match:
            self.last_detected_pattern = disconnection_match.pattern.text
            LOG.info("Pattern triggered transition: %s", self.last_detected_pattern)
        elif self._pending_ocr_frame is not None:
            # OCR verified this frame has no disconnection text: it is safe to
            # preserve as the frozen "last valid" screenshot.
            self.screenshots.update_from_capture(
                self._pending_ocr_frame, ConnectionState.CONNECTED
            )
        self._pending_ocr_frame = None

        transition = self.state_machine.process_detection(
            disconnection_match, ocr_success=True, timestamp=datetime.now()
        )
        if transition:
            self._apply_transition(transition)

        LOG.debug("OCR completed in %.1f ms", duration_ms)
        self._emit_stats()

    def _on_teams_log_match(self, pattern: str) -> None:
        if not self.monitoring:
            return
        if self.state_machine.state != ConnectionState.CONNECTED:
            return
        fake_pattern = DetectionPattern(text=pattern, is_regex=False)
        match = MatchResult(
            kind="disconnect", pattern=fake_pattern, matched_text=pattern
        )
        self.last_detected_pattern = pattern
        transition = self.state_machine.process_detection(
            match, ocr_success=True, timestamp=datetime.now()
        )
        if transition:
            self._apply_transition(transition)

    def _apply_transition(self, transition: StateTransition) -> None:
        if transition.show_overlay:
            frozen = self.screenshots.freeze(prefer_previous=False)
            if frozen is None and self.latest_capture is not None:
                frozen = self.latest_capture.copy()
            if frozen is not None and self.config.overlay_enabled:
                self.overlay_requested.emit(frozen)
                self._emit_log("Freeze overlay displayed")

        if transition.hide_overlay:
            self.overlay_hide_requested.emit()
            self.screenshots.clear_freeze()
            if transition.current == ConnectionState.CONNECTED:
                self.last_recovery_time = datetime.now().strftime("%H:%M:%S")
                self._emit_log("Freeze overlay removed")

        self.state_changed.emit(transition.current.value)
        self._emit_log(transition.reason)
        self._apply_timer_intervals()
        self._emit_stats()

    def _fast_banner_probe(self, image: QImage) -> bool:
        region = self.config.ocr_region or {
            "x": 0,
            "y": 0,
            "width": image.width(),
            "height": image.height(),
        }
        x0 = max(0, min(int(region.get("x", 0)), image.width() - 1))
        y0 = max(0, min(int(region.get("y", 0)), image.height() - 1))
        w = max(1, min(int(region.get("width", image.width())), image.width() - x0))
        h = max(1, min(int(region.get("height", image.height())), image.height() - y0))
        if w < 8 or h < 8:
            return False
        warm = 0
        total = 0
        step_x = max(1, w // 64)
        step_y = max(1, h // 32)
        for yy in range(y0, y0 + h, step_y):
            for xx in range(x0, x0 + w, step_x):
                color = image.pixel(xx, yy)
                r = (color >> 16) & 0xFF
                g = (color >> 8) & 0xFF
                b = color & 0xFF
                total += 1
                # Detect any saturated (non-neutral) pixel - catches orange, red,
                # yellow, blue banners, not just warm ones.
                mx = max(r, g, b)
                mn = min(r, g, b)
                if mx - mn > 50 and mx > 120:
                    warm += 1
        ratio = (warm / total) if total else 0.0
        LOG.debug("Fast probe ratio: %.3f (threshold %.2f)", ratio, FAST_PROBE_WARM_THRESHOLD)
        if ratio >= FAST_PROBE_WARM_THRESHOLD:
            LOG.info("Fast probe triggered: saturated pixel ratio %.3f", ratio)
        return total > 0 and ratio >= FAST_PROBE_WARM_THRESHOLD

    def _emit_log(self, message: str) -> None:
        LOG.info(message)
        self.log_message.emit(f"{datetime.now().strftime('%H:%M:%S')}  {message}")

    def _emit_stats(self) -> None:
        ocr_avg = sum(self.ocr_durations) / len(self.ocr_durations) if self.ocr_durations else 0.0
        ocr_max = max(self.ocr_durations) if self.ocr_durations else 0.0
        stats = {
            "state": self.state_machine.state.value,
            "monitor_index": self.config.monitor_index,
            "last_capture_time": self.last_capture_time,
            "last_ocr_time": self.last_ocr_time,
            "captures": self.captures,
            "ocr_count": self.ocr_count,
            "total_disconnections": self.state_machine.total_disconnections,
            "last_detected_pattern": self.last_detected_pattern,
            "last_recovery_time": self.last_recovery_time,
            "average_ocr_ms": ocr_avg,
            "max_ocr_ms": ocr_max,
            "last_capture_ms": self.last_capture_duration_ms,
            "capture_interval_seconds": self.config.capture_interval_seconds,
            "ocr_interval_seconds": self.config.ocr_interval_seconds,
            "skipped_ocr": self.skipped_ocr,
            "memory_mb": current_memory_mb(),
        }
        self.stats_changed.emit(stats)

