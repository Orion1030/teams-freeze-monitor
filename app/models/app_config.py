from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


APP_NAME = "TeamsFreezeMonitor"


DEFAULT_DISCONNECTION_PATTERNS = [
    "Reconnecting",
    "Reconnecting...",
    "Connection lost",
    "Trying to reconnect",
    "Network connection is poor",
    "Poor network quality",
    "You're experiencing network issues",
    "Unable to connect",
    "Connection interrupted",
    "Attempting to reconnect",
]

DEFAULT_RECOVERY_PATTERNS = [
    "Connection restored",
    "Connected",
    "You're connected",
]


@dataclass
class DetectionPattern:
    text: str
    is_regex: bool = False
    enabled: bool = True
    case_sensitive: bool = False

    @classmethod
    def from_any(cls, value: Any) -> "DetectionPattern":
        if isinstance(value, str):
            return cls(text=value)
        if isinstance(value, dict):
            return cls(
                text=str(value.get("text", "")),
                is_regex=bool(value.get("is_regex", value.get("regex", False))),
                enabled=bool(value.get("enabled", True)),
                case_sensitive=bool(value.get("case_sensitive", False)),
            )
        return cls(text=str(value))


@dataclass
class AppConfig:
    # Window/monitor selection
    target_hwnd: int | None = None
    monitor_index: int = 1
    
    # Capture settings
    capture_fps: int = 30
    
    # Analysis settings
    analysis_interval_ms: int = 250
    freeze_dwell_frames: int = 8
    recovery_dwell_frames: int = 4
    
    # Accumulator settings
    max_accumulator: float = 100.0
    increment_rate: float = 2.0
    decrement_rate: float = 8.0
    
    # Thresholds (None = calibrated)
    frozen_threshold: float | None = None
    active_threshold: float | None = None
    
    # Cache settings
    cache_expiry_ms: int = 30000
    
    # Calibration
    calibration_frames: int = 60
    conservative_multiplier: float = 2.0
    
    # Overlay
    click_through: bool = True
    stale_indicator: bool = True
    
    # ROI (relative coordinates 0-1)
    roi_x: float = 0.0
    roi_y: float = 0.0
    roi_width: float = 1.0
    roi_height: float = 1.0
    
    # Legacy OCR settings (disabled)
    ocr_enabled: bool = False
    ocr_region: dict[str, int] | None = field(
        default_factory=lambda: {"x": 0, "y": 0, "width": 1920, "height": 240}
    )
    ocr_threads: int = 0
    
    # Legacy
    teams_log_monitoring_enabled: bool = True
    emergency_hotkey: str = "Ctrl+Shift+F12"
    disconnection_patterns: list[DetectionPattern] = field(
        default_factory=lambda: [DetectionPattern(text=p) for p in DEFAULT_DISCONNECTION_PATTERNS]
    )
    recovery_patterns: list[DetectionPattern] = field(
        default_factory=lambda: [DetectionPattern(text=p) for p in DEFAULT_RECOVERY_PATTERNS]
    )

    def clamp(self) -> None:
        self.monitor_index = max(1, int(self.monitor_index))
        self.capture_fps = min(60, max(1, int(self.capture_fps)))
        self.analysis_interval_ms = min(1000, max(50, int(self.analysis_interval_ms)))
        self.freeze_dwell_frames = min(60, max(1, int(self.freeze_dwell_frames)))
        self.recovery_dwell_frames = min(60, max(1, int(self.recovery_dwell_frames)))
        self.max_accumulator = min(1000.0, max(10.0, float(self.max_accumulator)))
        self.increment_rate = min(50.0, max(0.1, float(self.increment_rate)))
        self.decrement_rate = min(50.0, max(0.1, float(self.decrement_rate)))
        self.cache_expiry_ms = min(300000, max(5000, int(self.cache_expiry_ms)))
        self.calibration_frames = min(300, max(10, int(self.calibration_frames)))
        self.conservative_multiplier = min(10.0, max(1.0, float(self.conservative_multiplier)))
        self.roi_x = max(0.0, min(1.0, float(self.roi_x)))
        self.roi_y = max(0.0, min(1.0, float(self.roi_y)))
        self.roi_width = max(0.01, min(1.0, float(self.roi_width)))
        self.roi_height = max(0.01, min(1.0, float(self.roi_height)))
        self.ocr_threads = min(64, max(0, int(self.ocr_threads)))

    def apply_profile(self, name: str) -> None:
        profiles = {
            "Ultra Lightweight": {"analysis_interval_ms": 500, "freeze_dwell": 12, "recovery_dwell": 6},
            "Balanced": {"analysis_interval_ms": 250, "freeze_dwell": 8, "recovery_dwell": 4},
            "Responsive": {"analysis_interval_ms": 100, "freeze_dwell": 4, "recovery_dwell": 2},
        }
        p = profiles.get(name, profiles["Balanced"])
        self.analysis_interval_ms = p["analysis_interval_ms"]
        self.freeze_dwell_frames = p["freeze_dwell"]
        self.recovery_dwell_frames = p["recovery_dwell"]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        cfg = cls()
        for field_name in (
            "target_hwnd",
            "monitor_index",
            "capture_fps",
            "analysis_interval_ms",
            "freeze_dwell_frames",
            "recovery_dwell_frames",
            "max_accumulator",
            "increment_rate",
            "decrement_rate",
            "frozen_threshold",
            "active_threshold",
            "cache_expiry_ms",
            "calibration_frames",
            "conservative_multiplier",
            "click_through",
            "stale_indicator",
            "roi_x",
            "roi_y",
            "roi_width",
            "roi_height",
            "ocr_enabled",
            "ocr_region",
            "ocr_threads",
            "teams_log_monitoring_enabled",
            "emergency_hotkey",
        ):
            if field_name in data:
                setattr(cfg, field_name, data[field_name])

        if "disconnection_patterns" in data:
            cfg.disconnection_patterns = [
                DetectionPattern.from_any(item) for item in data["disconnection_patterns"]
            ]
        if "recovery_patterns" in data:
            cfg.recovery_patterns = [DetectionPattern.from_any(item) for item in data["recovery_patterns"]]
        cfg.clamp()
        return cfg

    def to_dict(self) -> dict[str, Any]:
        self.clamp()
        return asdict(self)


def user_config_dir() -> Path:
    override = os.environ.get("TFM_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / f".{APP_NAME}"


def bundled_default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "settings.json"


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or user_config_dir() / "settings.json"

    def load(self) -> AppConfig:
        for candidate in (self.path, bundled_default_config_path()):
            try:
                if candidate.exists():
                    data = json.loads(candidate.read_text(encoding="utf-8"))
                    return AppConfig.from_dict(data)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
        return AppConfig()

    def save(self, config: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")

